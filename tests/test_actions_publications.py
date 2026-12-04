"""A recorded publication and its independent check retain separate evidence and metrics."""

from contextlib import contextmanager
import json

from cryptography.fernet import Fernet
from fastapi import HTTPException
import httpx
import pytest

from social import (
    actions as a,
    actions_publications as pub,
    actions_wordpress as wp,
    domain as d,
    orchestrator,
)


@pytest.fixture
def store(env, monkeypatch):
    who, pid, profile, pool = env
    monkeypatch.setattr(a, "connect", pool.connection)
    monkeypatch.setattr(orchestrator, "connect", pool.connection)
    with pool.connection() as c:
        c.execute(
            "INSERT INTO users(id,workspace_id,username,password_hash,role) VALUES(%s,%s,'qa-operator','unused','admin')",
            (who["user_id"], who["workspace_id"]),
        )
    return env


def _wordpress(store, monkeypatch, *, author, configured=True):
    who, pid, _, pool = store
    profile = d.create_profile(
        who, d.ProfileIn(persona_id=pid, platform="wordpress", handle="studio")
    )
    if configured:
        a.set_policy(
            a.PolicyIn(
                profile_id=profile["id"],
                action_type="post.verify",
                enabled=True,
                allowed_roles=["monitor"],
            ),
            who,
        )
    cipher = Fernet(Fernet.generate_key())
    from social import connectors

    monkeypatch.setattr(connectors, "vault", lambda: cipher)
    draft = d.create_draft(
        who, d.DraftIn(profile_id=profile["id"], title="Hello", body="Copy")
    )
    url = "https://studio.wordpress.com/hello/"
    with pool.connection() as c:
        c.execute(
            "INSERT INTO provider_apps(workspace_id,provider,client_id,secret) VALUES(%s,'wordpress','app','test')",
            (who["workspace_id"],),
        )
        c.execute(
            """INSERT INTO connections VALUES(%s,%s,'wordpress','studio.wordpress.com','822',%s,NULL,true,1)""",
            (
                who["workspace_id"],
                profile["id"],
                cipher.encrypt(b'{"access_token":"local-test"}'),
            ),
        )
        if author == "scheduler":
            c.execute(
                "UPDATE drafts SET started_at=now(),attempts=1 WHERE id=%s",
                (draft["id"],),
            )
        observed = d.published(c, draft, url, author)
    return (
        profile,
        observed,
        {
            "URL": url,
            "content": "<p>Copy</p>",
            "date": observed["published_at"].isoformat(),
            "ID": 1,
            "site_ID": 822,
            "status": "publish",
            "title": "Hello",
        },
    )


@pytest.mark.parametrize(
    "author,outcome,invalidated_first",
    [
        ("user:5", "verified", False),
        ("scheduler", "failed", False),
        ("scheduler", "uncertain", False),
        ("scheduler", "verified", True),
    ],
)
def test_recorded_publication_and_trusted_readback(
    store, monkeypatch, author, outcome, invalidated_first
):
    who, _, _, pool = store
    profile, draft, response = _wordpress(store, monkeypatch, author=author)
    if outcome == "failed":
        response["site_ID"] = 444
    elif outcome == "uncertain":
        del response["status"]

    @contextmanager
    def official(method, endpoint, **kw):
        assert (
            method == "GET"
            and endpoint
            == "https://public-api.wordpress.com/rest/v1.1/sites/822/posts/slug:hello"
        )
        yield httpx.Response(200, json=response)

    monkeypatch.setattr(wp.httpx, "stream", official)
    with pool.connection() as c:
        signal = c.execute("SELECT * FROM publication_signals").fetchone()
        publication_id = pub.observe_publication(c, draft, signal["source_event_id"])
        assert publication_id == pub.observe_publication(
            c, draft, signal["source_event_id"]
        )
        assert (
            pub.observe_publication(
                c, {**draft, "profile_id": -1}, signal["source_event_id"]
            )
            is None
        )
        assert orchestrator.consume_signal(c) and not orchestrator.consume_signal(c)
    hist = a.get_action_history(who, publication_id)
    assert [t["status"] for t in hist["transitions"]] == ["observed"]
    assert hist["evidence"][0]["kind"] == (
        "manual_attestation" if author.startswith("user:") else "provider_receipt"
    )
    assert a.action_metrics(profile["id"], who, "post.publish")["attempted"] == int(
        author == "scheduler"
    )
    if invalidated_first:
        a.correct(
            publication_id,
            a.CorrectionIn(
                reason="Operator rejected this report",
                evidence_id=hist["evidence"][0]["id"],
            ),
            who,
        )
    assert orchestrator.run_readback() and not orchestrator.run_readback()
    publication = a.get_action_status(who, publication_id)
    status = (
        "invalidated"
        if invalidated_first
        else ("verified" if outcome == "verified" else "uncertain")
    )
    assert publication["status"] == status
    by_type = {
        r["action_type"]: r
        for r in a.action_metrics(profile["id"], who, group_by="action_type")
    }
    assert by_type["post.publish"][status] == 1 and by_type["post.verify"][outcome] == 1
    assert len(a.list_executions(who, profile["id"], action_type="post.publish")) == 1
    check = a.list_executions(who, profile["id"], action_type="post.verify")[0]
    hist = a.get_action_history(who, publication_id)
    assert any(
        e["reference"].startswith("action_verifications:") for e in hist["evidence"]
    )
    if outcome == "verified" and not invalidated_first:
        before = a.get_action_history(who, check["id"])
        v = before["verifications"][0]
        with pool.connection() as c:
            pub.propagate_verdict(c, check, v["id"])
        assert a.get_action_history(who, publication_id) == hist
        e = a.append_action_evidence(
            who,
            check["id"],
            a.EvidenceIn(
                kind="manual_attestation", detail="Incorrect campaign assignment"
            ),
        )
        a.correct(
            check["id"],
            a.CorrectionIn(evidence_id=e["id"], reason="Wrong campaign"),
            who,
        )
        corrected = a.get_action_history(who, publication_id)
        assert len(corrected["corrections"]) == 1
        assert corrected["corrections"][0]["prior_status"] == "verified"
        assert a.action_metrics(profile["id"], who, "post.publish")["verified"] == 0
        assert a.action_metrics(profile["id"], who, "post.publish")["invalidated"] == 1
    assert "local-test" not in json.dumps(hist, default=str)


def test_unconfigured_publication_never_enqueued(store, monkeypatch):
    who, *_ = store
    _wordpress(store, monkeypatch, author="user:5", configured=False)
    assert a.list_executions(who) == []
    assert not orchestrator.run_readback()


def test_reclaimed_task_reuses_original_action_and_author(store):
    who, pid, profile, pool = store
    a.set_policy(
        a.PolicyIn(
            profile_id=profile,
            action_type="content.draft.create",
            enabled=True,
            allowed_roles=["content"],
        ),
        who,
    )
    with pool.connection() as c:
        keys = c.execute(
            """INSERT INTO agent_keys(workspace_id,persona_id,name,role,digest,issued_by)
          SELECT %s,%s,n,'content',convert_to(n,'utf8'),%s FROM unnest(ARRAY['Hermes','Codex']) n RETURNING id""",
            (who["workspace_id"], pid, who["user_id"]),
        ).fetchall()
    first, second = [
        {
            "workspace_id": who["workspace_id"],
            "persona_id": pid,
            "agent_id": k["id"],
            "agent_kind": "content",
        }
        for k in keys
    ]
    task = d.add_task(d.TaskIn(persona_id=pid, title="Document", kind="content"), who)
    t = task["id"]
    request = a.ActionRequest(
        profile_id=profile,
        action_type="content.draft.create",
        parameters={"title": "One", "body": "Same"},
        task_id=t,
        request_key="handoff-001",
    )
    d.claim_task(first, t)
    original = a.request_action(first, request)
    assert original["task_id"] == t
    with pytest.raises(HTTPException, match="409"):
        a.request_action(second, request)
    with pool.connection() as c:
        c.execute(
            "UPDATE tasks SET lease_until=clock_timestamp()-interval '1 minute' WHERE id=%s",
            (t,),
        )
    with pytest.raises(HTTPException, match="409"):
        a.request_action(first, request)
    d.claim_task(second, t)
    resumed = a.request_action(second, request)
    assert (
        resumed["id"] == original["id"]
        and resumed["requested_by"] == original["requested_by"]
    )
    with pytest.raises(HTTPException, match="409"):
        a.request_action(
            second,
            request.model_copy(
                update={"parameters": {"title": "Changed", "body": "Different"}}
            ),
        )
    with pytest.raises(HTTPException, match="409"):
        a.request_action(first, request.model_copy(update={"task_id": None}))
    assert len(a.list_executions(who)) == 1


def test_rollback_keeps_legacy_draft_event_and_observer_together(store, monkeypatch):
    who, pid, _, pool = store
    profile = d.create_profile(
        who, d.ProfileIn(persona_id=pid, platform="wordpress", handle="qa")
    )
    a.set_policy(
        a.PolicyIn(
            profile_id=profile["id"],
            action_type="post.verify",
            enabled=True,
            allowed_roles=["monitor"],
        ),
        who,
    )
    draft = d.create_draft(
        who, d.DraftIn(profile_id=profile["id"], title="Title", body="Body")
    )
    with pytest.raises(RuntimeError), pool.connection() as c:
        d.published(c, draft, "https://studio.wordpress.com/hello/", "scheduler")
        assert (
            c.execute("SELECT count(*) n FROM action_publications").fetchone()["n"] == 1
        )
        raise RuntimeError("Simulate failure before commit")
    assert d.list_drafts(who)[0]["status"] == "draft"
    assert not any(e["kind"] == "post.published" for e in d.list_events(who))
    assert a.list_executions(who) == []
    with pool.connection() as c:
        assert not orchestrator.consume_signal(c)


@pytest.mark.parametrize("changed", ["content", "identity"])
def test_readback_of_changed_destination_or_content_does_not_validate_original_work(
    store, monkeypatch, changed
):
    who, _, _, pool = store
    profile, draft, response = _wordpress(store, monkeypatch, author="scheduler")
    with pool.connection() as c:
        assert orchestrator.consume_signal(c)
        if changed == "content":
            c.execute(
                "UPDATE drafts SET title='Revised',revision=revision+1 WHERE id=%s",
                (draft["id"],),
            )
            response["title"] = "Revised"
        else:
            c.execute(
                "UPDATE connections SET remote_id='333' WHERE profile_id=%s",
                (profile["id"],),
            )
            response["site_ID"] = 333

    @contextmanager
    def changed_post(*args, **kw):
        yield httpx.Response(200, json=response)

    monkeypatch.setattr(wp.httpx, "stream", changed_post)
    assert orchestrator.run_readback()
    assert a.action_metrics(profile["id"], who, "post.verify")["verified"] == 1
    assert a.action_metrics(profile["id"], who, "post.publish")["verified"] == 0
    assert a.action_metrics(profile["id"], who, "post.publish")["uncertain"] == 1
