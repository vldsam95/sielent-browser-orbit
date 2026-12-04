from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from social import domain
from social import runtime as r
from social.auth import admin


@pytest.fixture
def api(env, monkeypatch):
    who, pid, profile, pool = env
    with pool.connection() as c:
        schema = (Path(r.__file__).with_suffix(".sql")).read_text()
        c.execute(schema)
        c.execute(schema)
    monkeypatch.setattr(r, "connect", pool.connection)
    app = FastAPI()
    app.include_router(r.router)
    app.dependency_overrides[admin] = lambda: who
    with TestClient(app) as client:
        yield client, who, pid, profile, pool


def new_host(client, name="win", capacity=1):
    res = client.post(
        "/api/runtime/hosts", json={"name": name, "host_type": "windows", "capacity": capacity}
    )
    assert res.status_code == 201, res.text
    assert res.headers["cache-control"] == "no-store"
    val = res.json()
    return val["id"], {"Authorization": "Bearer " + val["key"]}


def identity(client, pid, hid, name="Main"):
    res = client.post("/api/runtime/identities", json={"persona_id": pid, "host_id": hid, "name": name})
    assert res.status_code == 201, res.text
    return res.json()["id"]


def online(client, headers, expected=0):
    instance = str(uuid4())
    body = {"instance_id": instance, "expected_epoch": expected}
    res = client.post("/runtime/v1/connect", headers=headers, json=body)
    assert res.status_code == 200, res.text
    epoch = res.json()["epoch"]
    assert client.post("/runtime/v1/connect", headers=headers, json=body).json()["epoch"] == epoch
    assert client.post(
        "/runtime/v1/heartbeat",
        headers=headers,
        json={"epoch": epoch, "sequence": 1, "capabilities": ["orbit_draft", "unapproved_extension"]},
    ).json()["capabilities"] == ["orbit_draft"]
    return epoch


def reserve(client, headers, epoch, identity_id, key=None, capability="orbit_draft"):
    return client.post(
        "/runtime/v1/leases/acquire",
        headers=headers,
        json={
            "epoch": epoch,
            "identity_id": identity_id,
            "request_key": str(key or uuid4()),
            "capability": capability,
        },
    )


def end(client, headers, epoch, identity_id, fence, op):
    return client.post(
        f"/runtime/v1/leases/{identity_id}/{fence}/{op}", json={"epoch": epoch}, headers=headers
    )


def test_host_lifecycle_and_scope(api):
    client, who, pid, profile, _pool = api
    hid, h = new_host(client)
    second, h2 = new_host(client, "second")
    a = identity(client, pid, hid)
    b = identity(client, pid, second, "Alternate")
    bind = lambda i, ids: client.put(f"/api/runtime/identities/{i}/profiles", json={"profile_ids": ids})
    assert bind(a, [profile]).status_code == 200
    assert bind(b, [profile]).status_code == 409
    other = domain.create_persona(domain.PersonaIn(name="other"), who)["id"]
    unrelated = domain.create_profile(
        who, domain.ProfileIn(persona_id=other, platform="manual", handle="owned")
    )["id"]
    assert bind(a, [unrelated]).status_code == 404
    assert r.get_browser_identity_status(dict(who, agent_id=10, persona_id=pid), profile)["bound"]
    with pytest.raises(HTTPException) as e:
        r.get_browser_identity_status(dict(who, agent_id=10, persona_id=other), profile)
    assert e.value.status_code == 404
    assert client.get("/runtime/v1/status").status_code == 401
    epoch = online(client, h)
    online(client, h2)
    assert reserve(client, h2, 1, a).status_code == 404
    assert reserve(client, h, epoch, a, capability="unapproved_extension").status_code == 403
    key = uuid4()
    first = reserve(client, h, epoch, a, key)
    assert first.status_code == 200
    grant = first.json()
    assert reserve(client, h, epoch, a, key).json()["lease_id"] == grant["lease_id"]
    assert bind(a, []).status_code == 409
    assert (
        client.post(
            f"/runtime/v1/identities/{a}/1/report",
            headers=h,
            json={
                "epoch": epoch,
                "engine": "edge",
                "engine_version": "134.1",
                "auth_state": "signed_in",
                "health": "ready",
                "had_activity": True,
            },
        ).status_code
        == 200
    )
    scoped = r.get_browser_identity_status(dict(who, persona_id=pid), profile)
    assert scoped["health"] == "ready" and scoped["last_activity_at"] and "local_ref" not in scoped
    assert "local_ref" not in client.get("/api/runtime/identities").text
    assert "credential_digest" not in client.get("/api/runtime/hosts").text
    assert end(client, h, epoch, a, 1, "release").json()["state"] == "stopping"
    assert end(client, h, epoch, a, 1, "renew").status_code == 409
    assert reserve(client, h, epoch, a).status_code == 409
    assert end(client, h, epoch, a, 1, "stopped").json()["state"] == "released"
    assert end(client, h, epoch, a, 1, "stopped").status_code == 200
    assert reserve(client, h, epoch, a, key).status_code == 409
    assert reserve(client, h, epoch, a).json()["generation"] == 2
    assert end(client, h, epoch, a, 1, "stopped").status_code == 409
    assert end(client, h, epoch, a, 2, "renew").status_code == 200


def test_capacity_contention_and_idempotency(api):
    client, _, pid, _, pool = api
    hid, h = new_host(client)
    ids = [identity(client, pid, hid, name) for name in ["One", "Two", "Three"]]
    online(client, h)
    with ThreadPoolExecutor(max_workers=7) as ex:
        attempts = list(ex.map(lambda i: reserve(client, h, 1, i), ids * 2))
    assert sorted(r.status_code for r in attempts) == [200] + [409] * 5
    winner = next(res.json() for res in attempts if res.status_code == 200)
    key = uuid4()
    assert end(client, h, 1, winner["identity_id"], 1, "stopped").status_code == 200
    with ThreadPoolExecutor(max_workers=5) as ex:
        grants = list(ex.map(lambda _: reserve(client, h, 1, ids[0], key), range(5)))
    assert all(g.status_code == 200 for g in grants)
    assert len({g.json()["lease_id"] for g in grants}) == 1
    with pool.connection() as db:
        assert (
            db.execute("SELECT count(*) AS n FROM browser_leases WHERE state<>'released'").fetchone()[
                "n"
            ]
            == 1
        )


def test_expiry_quarantine_epoch_and_recovery(api):
    client, who, pid, _, pool = api
    hid, h = new_host(client)
    a = identity(client, pid, hid)
    epoch = online(client, h)
    reserve(client, h, epoch, a)
    host_who = {
        "workspace_id": who["workspace_id"],
        "host_id": hid,
        "credential_version": 1,
        "epoch": epoch,
    }
    with pool.connection() as db:
        assert r.lock_lease(db, host_who, a, 1, "orbit_draft")["persona_id"] == pid
    assert (
        client.post(
            "/runtime/v1/heartbeat", headers=h, json={"epoch": epoch, "sequence": 1, "capabilities": []}
        ).status_code
        == 409
    )
    assert (
        client.post(
            "/runtime/v1/connect",
            headers=h,
            json={"instance_id": str(uuid4()), "expected_epoch": epoch},
        ).status_code
        == 409
    )
    with pool.connection() as db:
        db.execute("UPDATE browser_leases SET expires_at=clock_timestamp()-interval '1 second'")
        assert r.reap_leases(db) == 1
        assert r.reap_leases(db) == 0
    assert end(client, h, epoch, a, 1, "renew").status_code == 409
    assert reserve(client, h, epoch, a).status_code == 409
    assert client.post(
        "/runtime/v1/heartbeat",
        headers=h,
        json={"epoch": epoch, "sequence": 2, "capabilities": ["orbit_draft"]},
    ).json()["stop_required"] == [{"identity_id": a, "generation": 1}]
    with pool.connection() as db:
        db.execute("UPDATE browser_hosts SET last_heartbeat=now()-interval '2 hours'")
    assert (
        client.post(
            "/runtime/v1/heartbeat",
            headers=h,
            json={"epoch": epoch, "sequence": 3, "capabilities": ["orbit_draft"]},
        ).status_code
        == 409
    )
    assert not client.get("/api/runtime/hosts").json()[0]["online"]
    next_epoch = online(client, h, expected=epoch)
    assert next_epoch == epoch + 1
    assert end(client, h, epoch, a, 1, "stopped").status_code == 409
    assert reserve(client, h, next_epoch, a).status_code == 409
    assert end(client, h, next_epoch, a, 1, "stopped").status_code == 200
    assert reserve(client, h, next_epoch, a).json()["generation"] == 2
    assert (
        client.post("/runtime/v1/disconnect", headers=h, json={"epoch": next_epoch}).status_code == 200
    )
    assert client.get("/runtime/v1/status", headers=h).json()["leases"][0]["state"] == "quarantined"


def test_pause_revocation_rotation_and_scope(api):
    client, who, pid, _, pool = api
    hid, h = new_host(client)
    a = identity(client, pid, hid)
    online(client, h)
    reserve(client, h, 1, a)
    assert client.post(f"/api/runtime/hosts/{hid}/pause").status_code == 200
    assert end(client, h, 1, a, 1, "renew").status_code == 409
    assert client.post(f"/api/runtime/hosts/{hid}/resume").status_code == 200
    assert reserve(client, h, 1, a).status_code == 409
    assert client.post(f"/api/runtime/hosts/{hid}/revoke").status_code == 200
    assert client.get("/runtime/v1/status", headers=h).status_code == 401
    rotated = client.post(f"/api/runtime/hosts/{hid}/rotate").json()["key"]
    new = {"Authorization": "Bearer " + rotated}
    epoch = online(client, new, expected=1)
    assert client.get("/runtime/v1/status", headers=h).status_code == 401
    with pool.connection() as db, pytest.raises(HTTPException) as e:
        r.lock_lease(
            db,
            {
                "workspace_id": who["workspace_id"],
                "host_id": hid,
                "credential_version": 1,
                "epoch": epoch,
            },
            a,
            1,
        )
    assert e.value.status_code == 401
    assert end(client, new, epoch, a, 1, "stopped").status_code == 200
    assert reserve(client, new, epoch, a).json()["generation"] == 2
    foreign = dict(who, workspace_id=who["workspace_id"] + 42)
    assert r.hosts(100, 0, foreign) == []
    with pytest.raises(HTTPException):
        r.manage_host(hid, "revoke", foreign)
    assert rotated not in client.get("/api/runtime/events").text


def test_recovery_skips_inflight_on_time_renewal(api, monkeypatch):
    """An uncommitted, timely renewal must not look expired to a separate recovery reader."""
    from social import actions, runs

    client, who, pid, profile, pool = api
    for mod in (actions, runs):
        monkeypatch.setattr(mod, "connect", pool.connection)
    with pool.connection() as db:
        db.execute(
            """INSERT INTO users(id,workspace_id,username,password_hash,role)
                      VALUES(%s,%s,'runtime-admin','test','admin')""",
            (who["user_id"], who["workspace_id"]),
        )
    actions.set_policy(
        actions.PolicyIn(
            profile_id=profile,
            action_type="content.draft.create",
            allowed_roles=["content"],
            enabled=True,
        ),
        who,
    )
    action = actions.request_action(
        who,
        actions.ActionRequest(
            profile_id=profile,
            action_type="content.draft.create",
            request_key=str(uuid4()),
            parameters={"title": "QA", "body": "Fixture"},
        ),
    )
    hid, h = new_host(client)
    iid = identity(client, pid, hid)
    assert (
        client.put(
            f"/api/runtime/identities/{iid}/profiles", json={"profile_ids": [profile]}
        ).status_code
        == 200
    )
    epoch = online(client, h)
    grant = reserve(client, h, epoch, iid).json()
    principal = {
        "workspace_id": who["workspace_id"],
        "host_id": hid,
        "credential_version": 1,
        "epoch": epoch,
    }
    fence = {"identity_id": iid, "generation": grant["generation"], "epoch": epoch}
    job = runs.claim(runs.Claim(**fence, harness="test", request_key=uuid4()), principal)["run"]
    with pool.connection() as db:
        deadline = db.execute(
            """UPDATE browser_leases SET expires_at=clock_timestamp()+interval '1.5 seconds'
                               WHERE id=%s RETURNING expires_at""",
            (grant["lease_id"],),
        ).fetchone()["expires_at"]
    with pool.connection() as renewal, pool.connection() as sweeper:
        r.lock_lease(renewal, principal, iid, grant["generation"], "orbit_draft")
        renewal.execute(
            "UPDATE browser_leases SET expires_at=clock_timestamp()+interval '90 seconds' WHERE id=%s",
            (grant["lease_id"],),
        )
        # The old version expires while the heartbeat/renew transaction retains the host lock.
        sweeper.execute(
            "SELECT pg_sleep(greatest(0,extract(epoch FROM %s::timestamptz-clock_timestamp())+0.02))",
            (deadline,),
        )
        assert r.reap_leases(sweeper) == 0
        assert runs.recover_interrupted(sweeper) == 0
    assert runs.execute(job["id"], runs.Fence(**fence), principal)["status"] == "completed"
    assert actions.get_action_status(who, action["id"])["status"] == "verified"
