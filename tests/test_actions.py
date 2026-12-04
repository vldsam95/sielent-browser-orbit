"""The real ledger, frozen provider mock, and disposable PostgreSQL schemas."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
from uuid import uuid4

from cryptography.fernet import Fernet
from fastapi import HTTPException
import httpx
import psycopg
from pydantic import ValidationError
import pytest

from social import actions as a, domain as d, actions_wordpress as wp


@pytest.fixture
def ledger(env, monkeypatch):
    who, pid, profile, pool = env
    with pool.connection() as c:
        for file in ("agents.sql", "actions.sql", "actions.sql"):
            c.execute(
                (Path(__file__).resolve().parents[1] / "social" / file).read_text()
            )
        c.execute(
            "INSERT INTO users(id,workspace_id,username,password_hash,role) VALUES(%s,%s,'operator','unused','admin')",
            (who["user_id"], who["workspace_id"]),
        )
    monkeypatch.setattr(a, "connect", pool.connection)
    return who, pid, profile, pool


def allow(who, profile, enabled=True, action="content.draft.create", roles=None):
    if roles is None:
        roles = (
            ["content", "reply"] if action == "content.draft.create" else ["monitor"]
        )
    return a.set_policy(
        a.PolicyIn(
            profile_id=profile, action_type=action, enabled=enabled, allowed_roles=roles
        ),
        who,
    )


def draft(profile, key="stable-001", body="Body"):
    return a.ActionRequest(
        profile_id=profile,
        action_type="content.draft.create",
        parameters={"title": "Title", "body": body},
        request_key=key,
    )


def runtime(who, pid):
    return {"workspace_id": who["workspace_id"], "persona_id": pid, "runtime_id": 42}


def fenced(host, id, stages, **fence):
    for stage in stages:
        a.advance_runtime(host, id, stage, **fence)


def test_registry_denies_default_and_idempotent_queue(ledger):
    who, pid, profile, pool = ledger
    assert a.get_available_actions(who, profile) == []
    with pytest.raises(HTTPException, match="403"):
        a.request_action(who, draft(profile))
    allow(who, profile)
    assert [s["action_type"] for s in a.get_available_actions(who, profile)] == [
        "content.draft.create"
    ]
    with pytest.raises(HTTPException, match="409"):
        allow(who, profile, action="post.publish", roles=[])
    with ThreadPoolExecutor(max_workers=8) as threads:
        ids = list(
            threads.map(
                lambda _: a.request_action(who, draft(profile))["id"], range(24)
            )
        )
    assert len(set(ids)) == 1
    with pytest.raises(HTTPException, match="409"):
        a.request_action(who, draft(profile, body="changed"))
    with pytest.raises(ValidationError):
        a.request_action(
            who,
            draft(profile).model_copy(
                update={"parameters": {"instructions": "arbitrary"}}
            ),
        )
    with pytest.raises(HTTPException, match="404"):
        a.get_action_status({**who, "workspace_id": -1}, ids[0])
    with pytest.raises(HTTPException, match="404"):
        a.get_action_history({**who, "persona_id": pid + 999}, ids[0])
    hist = a.get_action_history(who, ids[0])
    assert [r["status"] for r in hist["transitions"]] == ["queued", "requested"]


def test_execution_verification_and_correction(ledger):
    who, pid, profile, pool = ledger
    allow(who, profile)
    f = {"run_id": str(uuid4()), "lease_id": 1}
    host = runtime(who, pid)
    id = a.request_action(who, draft(profile))["id"]
    with pytest.raises(HTTPException, match="409"):
        a.verify_action(who, id)
    fenced(host, id, ["leased", "running"], **f)
    with pytest.raises(HTTPException, match="409"):
        a.advance_runtime(host, id, "verified", **f)
    with pytest.raises(HTTPException, match="409"):
        a.materialize_draft(host, id, run_id=f["run_id"], lease_id=2)
    with pool.connection() as c:
        assert a.materialize_draft(host, id, db=c, **f)["status"] == "observed"
        assert a.materialize_draft(host, id, db=c, **f)["status"] == "observed"
    assert len(d.list_drafts(who)) == 1
    assert a.action_metrics(profile, who) == dict(
        attempted=1, verified=0, failed=0, uncertain=0, invalidated=0
    )
    assert a.verify_action(host, id, **f)["status"] == "verified"
    assert a.verify_action(host, id, **f)["status"] == "verified"
    e = a.append_action_evidence(
        who,
        id,
        a.EvidenceIn(kind="manual_attestation", detail="Wrong campaign assignment"),
    )
    correction = a.CorrectionIn(evidence_id=e["id"], reason="Wrong campaign")
    assert a.correct(id, correction, who)["status"] == "invalidated"
    assert a.correct(id, correction, who)["status"] == "invalidated"
    hist = a.get_action_history(who, id)
    assert len(hist["corrections"]) == 1 and len(hist["verifications"]) == 1
    assert a.action_metrics(profile, who) == dict(
        attempted=1, verified=0, failed=0, uncertain=0, invalidated=1
    )
    assert [x["status"] for x in reversed(hist["transitions"])] == [
        "requested",
        "queued",
        "leased",
        "running",
        "attempted",
        "observed",
        "verified",
        "invalidated",
    ]
    with pytest.raises(psycopg.Error), pool.connection() as c:
        c.execute(
            "UPDATE action_verifications SET detail='changed' WHERE execution_id=%s",
            (id,),
        )


def test_revocation_fences_recovery_and_outcomes(ledger):
    who, pid, profile, pool = ledger
    allow(who, profile)
    with pool.connection() as c:
        key = c.execute(
            """INSERT INTO agent_keys(workspace_id,persona_id,name,role,digest,issued_by)
                     VALUES(%s,%s,'agent','content','fake',%s) RETURNING id""",
            (who["workspace_id"], pid, who["user_id"]),
        ).fetchone()["id"]
    agent = {
        "workspace_id": who["workspace_id"],
        "persona_id": pid,
        "agent_id": key,
        "agent_kind": "content",
    }
    host = runtime(who, pid)
    lease = {"run_id": uuid4(), "lease_id": 1}
    id = a.request_action(agent, draft(profile))["id"]
    fenced(host, id, ["leased", "running"], **lease)
    with pool.connection() as c:
        assert a.recover_runtime(c, host, id, **lease)["status"] == "queued"
    with pytest.raises(HTTPException, match="409"):
        a.materialize_draft(host, id, **lease)
    lease = {"run_id": uuid4(), "lease_id": 2}
    fenced(host, id, ["leased", "running", "attempted"], **lease)
    with pool.connection() as c:
        assert a.recover_runtime(c, host, id, **lease)["status"] == "uncertain"
    assert a.verify_action(who, id)["status"] == "uncertain"
    id2 = a.request_action(agent, draft(profile, "stable-002"))["id"]
    with pool.connection() as c:
        c.execute("UPDATE agent_keys SET revoked_at=now() WHERE id=%s", (key,))
        assert not c.execute(
            "SELECT id FROM eligible_action_queue WHERE id=%s", (id2,)
        ).fetchone()
    with pytest.raises(HTTPException, match="403"):
        a.advance_runtime(host, id2, "leased", **lease)
    id3 = a.request_action(who, draft(profile, "stable-003"))["id"]
    fenced(host, id3, ["leased", "running"], **lease)
    allow(who, profile, False)
    with pytest.raises(HTTPException, match="403"):
        a.materialize_draft(host, id3, **lease)
    assert a.cancel_execution(id3, who)["status"] == "cancelled"


def test_proposal_is_metadata_and_false_evidence(ledger):
    who, pid, profile, pool = ledger
    spec = {
        **a.CATALOG["content.draft.create"],
        "action_type": "unsafe.external.exec",
        "persona_id": pid,
    }
    proposal = a.propose_action_definition(who, a.DefinitionProposal(**spec))
    assert proposal["lifecycle"] == "proposed"
    a.review(
        proposal["id"], a.ReviewIn(lifecycle="validated", note="Design reviewed"), who
    )
    with pytest.raises(HTTPException, match="409"):
        a.review(proposal["id"], a.ReviewIn(lifecycle="tested", note="Attempt"), who)
    with pytest.raises(ValidationError):
        a.DefinitionProposal(
            **{
                **spec,
                "input_schema": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {"cmd": {"$ref": "https://example.org/schema"}},
                },
            }
        )
    allow(who, profile)
    id = a.request_action(who, draft(profile))["id"]
    for bad in (
        "javascript:alert(1)",
        "http://example.org/",
        "https://abc:pw@example.org",
        "https://127.0.0.1/",
    ):
        with pytest.raises(ValidationError):
            a.EvidenceIn(kind="permalink", source_url=bad, detail="x")
    with pytest.raises(HTTPException, match="422"):
        a.append_action_evidence(
            who,
            id,
            a.EvidenceIn(
                kind="screenshot_ref", detail="not authorized", reference="99"
            ),
        )
    a.append_action_evidence(
        who, id, a.EvidenceIn(kind="dom_observation", detail="UI says succeeded")
    )
    assert a.get_action_status(who, id)["status"] == "queued"
    assert a.action_metrics(profile, who)["verified"] == 0


def test_wrong_draft_attribution_remains_uncertain(ledger):
    who, pid, profile, pool = ledger
    allow(who, profile)
    id = a.request_action(who, draft(profile))["id"]
    host = runtime(who, pid)
    lease = {"run_id": uuid4(), "lease_id": 1}
    fenced(host, id, ["leased", "running"], **lease)
    x = a.materialize_draft(host, id, **lease)
    with pool.connection() as c:
        c.execute(
            "UPDATE drafts SET requested_by='user:999' WHERE id=%s", (x["draft_id"],)
        )
    assert a.verify_action(who, id)["status"] == "uncertain"


def test_wordpress_authority_and_fixed_endpoint(ledger, monkeypatch):
    who, pid, _, pool = ledger
    fernet = Fernet(Fernet.generate_key())
    from social import connectors

    monkeypatch.setattr(connectors, "vault", lambda: fernet)
    pr = d.create_profile(
        who, d.ProfileIn(persona_id=pid, platform="wordpress", handle="demo")
    )
    allow(who, pr["id"], action="post.verify")
    now = datetime.now(timezone.utc)
    url = "https://demo.wordpress.com/2026/hello/"
    with pool.connection() as c:
        c.execute(
            "INSERT INTO provider_apps(workspace_id,provider,client_id,secret) VALUES(%s,'wordpress','fake','opaque')",
            (who["workspace_id"],),
        )
        c.execute(
            """INSERT INTO connections VALUES(%s,%s,'wordpress','demo.wordpress.com','821',%s,NULL,true,1)""",
            (
                who["workspace_id"],
                pr["id"],
                fernet.encrypt(b'{"access_token":"test-only"}'),
            ),
        )
        did = c.execute(
            """INSERT INTO drafts(workspace_id,persona_id,profile_id,title,body,requested_by,status,published_at,url)
                        VALUES(%s,%s,%s,'Title','First line','user:5','published',%s,%s) RETURNING id""",
            (who["workspace_id"], pid, pr["id"], now, url),
        ).fetchone()["id"]
    host = {"workspace_id": who["workspace_id"], "persona_id": pid, "runtime_id": 0}
    response = {
        "site_ID": 821,
        "ID": 303,
        "URL": url,
        "title": "Title",
        "content": "<p>First line</p>",
        "status": "publish",
        "date": now.isoformat(),
    }

    @contextmanager
    def official(method, endpoint, **kwargs):
        assert (
            method == "GET"
            and endpoint
            == "https://public-api.wordpress.com/rest/v1.1/sites/821/posts/slug:hello"
        )
        assert (
            kwargs["follow_redirects"] is False
            and kwargs["headers"]["Authorization"] == "Bearer test-only"
        )
        yield httpx.Response(200, json=response)

    monkeypatch.setattr(wp.httpx, "stream", official)
    for i, expected in enumerate(("verified", "failed", "uncertain")):
        req = a.ActionRequest(
            action_type="post.verify",
            profile_id=pr["id"],
            parameters={"draft_id": did},
            request_key=f"post-check-{i}",
        )
        row = a.request_action(
            {
                "workspace_id": who["workspace_id"],
                "persona_id": pid,
                "system": "scheduler",
            },
            req,
        )
        id = row["id"]
        f = {"run_id": uuid4(), "lease_id": 1}
        fenced(host, id, ["leased", "running", "attempted"], **f)
        probe = a.prepare_wordpress(host, id, **f)
        if i == 1:
            response["site_ID"] = 222
        if i == 2:
            response.pop("URL")
        verdict = a.fetch_wordpress(probe)
        assert a.finish_wordpress(host, id, probe, verdict, **f)["status"] == expected
        trail = a.get_action_history(who, id)
        assert ("observed" in [t["status"] for t in trail["transitions"]]) == (i != 2)
        assert "test-only" not in json.dumps(trail, default=str)
    assert a.action_metrics(pr["id"], who) == dict(
        attempted=3, verified=1, failed=1, uncertain=1, invalidated=0
    )
