"""Networked pilot, lease recovery, artifact lifecycle and publication event integration."""

import base64
import hashlib
import io
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from uuid import uuid4

import pytest
import uvicorn
from fastapi import HTTPException
from fastapi.testclient import TestClient
from PIL import Image

from social import (
    actions,
    artifacts,
    domain,
    orchestrator,
    reconciliation,
    runs,
    runtime,
)
from social.main import app

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def workspace(env, monkeypatch):
    who, persona, profile, pool = env
    with pool.connection() as db:
        db.execute(
            """INSERT INTO users(id,workspace_id,username,password_hash,role)
                      VALUES(%s,%s,'pilot','qa','admin')""",
            (who["user_id"], who["workspace_id"]),
        )
    for module in (actions, artifacts, runs, runtime, orchestrator):
        monkeypatch.setattr(module, "connect", pool.connection)
    actions.set_policy(
        actions.PolicyIn(
            profile_id=profile,
            action_type="content.draft.create",
            enabled=True,
            allowed_roles=["content"],
        ),
        who,
    )
    host = runtime.register(runtime.HostIn(name="pilot", host_type="windows"), who)
    identity = runtime.create_identity(
        runtime.IdentityIn(name="pilot", host_id=host["id"], persona_id=persona), who
    )
    runtime.bind_profiles(identity["id"], runtime.Bindings(profile_ids=[profile]), who)
    return who, persona, profile, pool, host, identity["id"]


def queued(who, profile):
    return actions.request_action(
        who,
        actions.ActionRequest(
            profile_id=profile,
            action_type="content.draft.create",
            request_key=str(uuid4()),
            parameters={"title": "QA", "body": "local QA"},
        ),
    )


def test_downloaded_bridge_end_to_end(workspace, monkeypatch, tmp_path):
    who, _, profile, pool, host, identity = workspace
    action = queued(who, profile)
    # Actual packaged file fetched over a private HTTP listener running the app.
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    origin = f"http://127.0.0.1:{sock.getsockname()[1]}"
    monkeypatch.setenv("PUBLIC_ORIGIN", origin)
    server = uvicorn.Server(
        uvicorn.Config(app, lifespan="off", log_level="error", access_log=False)
    )
    thread = threading.Thread(
        target=server.run, kwargs={"sockets": [sock]}, daemon=True
    )
    thread.start()
    try:
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.02)
        assert server.started
        from urllib.request import urlopen

        local = tmp_path / "orbit_bridge.py"
        with urlopen(origin + "/static/desktop/orbit_bridge.py", timeout=5) as response:
            local.write_bytes(response.read())
        with urlopen(
            origin + "/static/desktop/orbit_bridge.sha256", timeout=5
        ) as response:
            assert (
                hashlib.sha256(local.read_bytes()).hexdigest()
                == response.read().decode().split()[0]
            )
        command = [
            sys.executable,
            str(local),
            "--server",
            origin,
            "--identity",
            str(identity),
            "--once",
        ]
        options = {
            "env": {**os.environ, "ORBIT_HOST_TOKEN": host["key"]},
            "capture_output": True,
            "text": True,
            "timeout": 20,
        }
        first = subprocess.run(command, check=False, **options)
        assert first.returncode == 0 and "completed" in first.stdout, (
            first.stderr,
            first.stdout,
        )
        idle = subprocess.run(command, check=False, **options)
        assert idle.returncode == 0 and "No eligible" in idle.stdout
        assert (
            host["key"] not in first.stdout + first.stderr + idle.stdout + idle.stderr
        )
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        sock.close()
    assert actions.get_action_status(who, action["id"])["status"] == "verified"
    with pool.connection() as db:
        assert db.execute("SELECT count(*) n FROM browser_leases").fetchone()["n"] == 1
        assert db.execute("SELECT count(*) n FROM drafts").fetchone()["n"] == 1


def test_two_harnesses_resume_a_pre_dispatch_run(workspace):
    who, _persona, profile, pool, host, identity = workspace
    action = queued(who, profile)
    principal = {
        "workspace_id": who["workspace_id"],
        "host_id": host["id"],
        "credential_version": 1,
    }

    def start(expected_epoch, name):
        epoch = runtime.open_session(
            runtime.OpenSession(instance_id=uuid4(), expected_epoch=expected_epoch),
            principal,
        )["epoch"]
        runtime.heartbeat(
            runtime.Heartbeat(epoch=epoch, sequence=1, capabilities=["orbit_draft"]),
            principal,
        )
        if expected_epoch:
            runtime.stop(
                identity, 1, "stopped", runtime.Session(epoch=epoch), principal
            )
        lease = runtime.acquire(
            runtime.Reservation(identity_id=identity, epoch=epoch, request_key=uuid4()),
            principal,
        )
        claim = runs.Claim(
            identity_id=identity,
            epoch=epoch,
            generation=lease["generation"],
            request_key=uuid4(),
            harness=name,
        )
        run = runs.claim(claim, principal)["run"]
        assert run == runs.claim(claim, principal)["run"]
        return run, runs.Fence(
            **claim.model_dump(include={"generation", "epoch", "identity_id"})
        )

    first, stale = start(0, "mock_hermes")
    runtime.disconnect(runtime.Session(epoch=1), principal)
    with pool.connection() as db:
        assert runs.recover_interrupted(db) == 1
        assert runs.recover_interrupted(db) == 0
    assert actions.get_action_status(who, action["id"])["status"] == "queued"
    second, live = start(1, "mock_codex")
    assert second["id"] != first["id"]
    with pytest.raises(HTTPException) as denied:
        runs.execute(first["id"], stale, principal)
    assert denied.value.status_code == 409
    result = runs.execute(second["id"], live, principal)
    assert result == runs.execute(second["id"], live, principal)
    assert actions.get_action_status(who, action["id"])["status"] == "verified"
    with pool.connection() as db:
        assert db.execute("SELECT count(*) AS n FROM drafts").fetchone()["n"] == 1


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX filesystem permissions or Unix sockets")
def test_evidence_protected_integrity_and_purge(workspace, monkeypatch, tmp_path):
    who, _, profile, pool, _, _ = workspace
    action = queued(who, profile)
    monkeypatch.delenv("ORBIT_EVIDENCE_DIR", raising=False)
    assert not artifacts.availability(who)["enabled"]
    root = tmp_path / "private"
    root.mkdir(mode=0o700)
    monkeypatch.setenv("ORBIT_EVIDENCE_DIR", str(root))
    assert artifacts.availability(who)["enabled"]
    image = io.BytesIO()
    Image.new("RGBA", (20, 20), "orange").save(image, format="PNG")
    data = artifacts.Screenshot(
        png_base64=base64.b64encode(image.getvalue()).decode(),
        reviewed_and_redacted=True,
    )
    with pytest.raises(HTTPException):
        artifacts.upload(
            action["id"], data.model_copy(update={"png_base64": "bad"}), who
        )
    row = artifacts.upload(action["id"], data, who)
    assert artifacts.upload(action["id"], data, who) == row
    wrong = {**who, "workspace_id": who["workspace_id"] + 1}
    with pytest.raises(HTTPException, match="404"):
        artifacts.download(action["id"], row["id"], wrong)
    with TestClient(app) as client:
        assert (
            client.get(
                f"/api/actions/{action['id']}/screenshots/{row['id']}"
            ).status_code
            == 401
        )
    res = artifacts.download(action["id"], row["id"], who)
    assert res.headers["cache-control"] == "private, no-store"
    assert hashlib.sha256(res.body).hexdigest() == row["sha256"]
    (file,) = root.iterdir()
    assert file.stat().st_mode & 0o777 == 0o600
    assert artifacts.inspect_files() == {
        "verified": 1,
        "missing": 0,
        "damaged": 0,
        "old_orphans": 0,
        "removed": 0,
    }
    orphan = root / str(uuid4())
    orphan.write_bytes(b"uncommitted old test blob")
    os.utime(orphan, (time.time() - 90000, time.time() - 90000))
    assert artifacts.inspect_files(clean_orphans=True)["removed"] == 1
    file.write_bytes(b"corrupted QA fixture")
    assert artifacts.inspect_files()["damaged"] == 1
    with pytest.raises(HTTPException, match="503"):
        artifacts.download(action["id"], row["id"], who)
    with pool.connection() as db:
        db.execute("UPDATE action_artifacts SET expires_at=now()")
        artifacts.expire(db)
        assert db.execute("SELECT count(*) n FROM action_evidence").fetchone()["n"] == 1
    assert not file.exists()


def test_publication_signal_and_reconciliation(workspace):
    who, persona, _, pool, _, _ = workspace
    wp = domain.create_profile(
        who, domain.ProfileIn(persona_id=persona, platform="wordpress", handle="qa")
    )
    actions.set_policy(
        actions.PolicyIn(
            profile_id=wp["id"],
            action_type="post.verify",
            enabled=True,
            allowed_roles=["monitor"],
        ),
        who,
    )
    draft = domain.create_draft(
        who, domain.DraftIn(profile_id=wp["id"], title="Sample", body="Fixture")
    )
    with pool.connection() as db:
        domain.published(db, draft, "https://qa.wordpress.com/test", "scheduler")
        signal = db.execute("SELECT * FROM publication_signals").fetchone()
        orchestrator.enqueue_publication(db, draft, signal["source_event_id"])
        assert orchestrator.consume_signal(db)
        assert not orchestrator.consume_signal(db)
    # An unconnected private profile has no independent provider read. No network request.
    assert orchestrator.run_readback()
    assert not orchestrator.run_readback()
    with pool.connection() as db:
        action = db.execute(
            "SELECT * FROM action_executions WHERE action_type='post.verify'"
        ).fetchone()
        assert action["status"] == "uncertain"
        assert action["request_key"] == str(signal["correlation_id"])
        assert (
            db.execute("SELECT count(*) n FROM action_review_tasks").fetchone()["n"]
            == 1
        )
        reconciliation.sync_task(db, action)
        assert (
            db.execute("SELECT count(*) n FROM action_review_tasks").fetchone()["n"]
            == 1
        )
        assert db.execute("SELECT kind FROM tasks").fetchone()["kind"] == "monitor"


def test_multi_identity_poll_is_bounded_and_scoped(workspace):
    who, persona, profile, pool, host, identity = workspace
    principal = {
        "workspace_id": who["workspace_id"],
        "host_id": host["id"],
        "credential_version": 1,
    }
    identity2 = runtime.create_identity(
        runtime.IdentityIn(name="second", host_id=host["id"], persona_id=persona), who
    )["id"]
    profile2 = domain.create_profile(
        who, domain.ProfileIn(persona_id=persona, platform="medium", handle="second")
    )["id"]
    runtime.bind_profiles(identity2, runtime.Bindings(profile_ids=[profile2]), who)
    actions.set_policy(
        actions.PolicyIn(
            profile_id=profile2,
            action_type="content.draft.create",
            enabled=True,
            allowed_roles=["content"],
        ),
        who,
    )
    queued(who, profile)
    queued(who, profile2)
    epoch = runtime.open_session(
        runtime.OpenSession(instance_id=uuid4(), expected_epoch=0), principal
    )["epoch"]
    runtime.heartbeat(
        runtime.Heartbeat(epoch=epoch, sequence=1, capabilities=["orbit_draft"]),
        principal,
    )
    query = runs.Poll(epoch=epoch, identity_ids=[identity, identity2])
    assert runs.ready(query, principal) == {"free": 1, "ready": [identity]}
    with pool.connection() as db:
        db.execute("UPDATE browser_hosts SET capacity=2 WHERE id=%s", (host["id"],))
    assert runs.ready(query, principal) == {"free": 2, "ready": [identity, identity2]}
    with pytest.raises(HTTPException, match="404"):
        runs.ready(runs.Poll(epoch=epoch, identity_ids=[identity, 100000]), principal)
    with pool.connection() as db:
        assert (
            db.execute("SELECT count(*) AS n FROM browser_leases").fetchone()["n"] == 0
        )


def test_checkpoint_rechecks_lease_after_lock_wait(workspace):
    from concurrent.futures import ThreadPoolExecutor

    who, persona, _, pool, _, _ = workspace
    task_id = domain.add_task(
        domain.TaskIn(persona_id=persona, title="Lock QA", kind="content"), who
    )["id"]
    domain.claim_task(who, task_id)
    with ThreadPoolExecutor(max_workers=1) as executor:
        with pool.connection() as db:
            db.execute("SELECT id FROM tasks WHERE id=%s FOR UPDATE", (task_id,))
            pending = executor.submit(
                runs.save_checkpoint, who, task_id, 0, "progress", "check"
            )
            # Wait for actual advisory/row contention. Set the end of the lease
            # after the waiting transaction started and before the lock is released.
            for _ in range(60):
                db.execute("SELECT pg_stat_clear_snapshot()")
                blockers = db.execute("""SELECT EXISTS(SELECT 1 FROM pg_stat_activity
                    WHERE pg_backend_pid()=ANY(pg_blocking_pids(pid))) AS waiting""").fetchone()[
                    "waiting"
                ]
                if blockers:
                    break
                time.sleep(0.025)
            assert blockers
            db.execute(
                "UPDATE tasks SET lease_until=clock_timestamp() WHERE id=%s", (task_id,)
            )
        with pytest.raises(HTTPException, match="409"):
            pending.result(timeout=5)


def test_fleet_poll_and_concurrent_drafts(workspace):
    from concurrent.futures import ThreadPoolExecutor

    who, _, _, pool, host, _ = workspace
    wid = who["workspace_id"]
    principal = {"workspace_id": wid, "host_id": host["id"], "credential_version": 1}
    with pool.connection() as db:
        db.execute("UPDATE browser_hosts SET capacity=4 WHERE id=%s", (host["id"],))
        db.execute(
            """INSERT INTO personas(workspace_id,name,kind)
                      SELECT %s,'fleet-'||i,'brand' FROM generate_series(1,60) i""",
            (wid,),
        )
        db.execute(
            """INSERT INTO profiles(workspace_id,persona_id,platform,handle)
                      SELECT workspace_id,id,'medium',name||'-'||i FROM personas,generate_series(1,5) i
                      WHERE workspace_id=%s AND name LIKE 'fleet-%%'""",
            (wid,),
        )
        identities = db.execute(
            """INSERT INTO browser_identities(workspace_id,persona_id,host_id,name,local_ref)
                      SELECT workspace_id,id,%s,name,gen_random_uuid() FROM personas
                      WHERE workspace_id=%s AND name LIKE 'fleet-%%' RETURNING id""",
            (host["id"], wid),
        ).fetchall()
        profiles = db.execute("""INSERT INTO browser_profile_bindings(workspace_id,identity_id,persona_id,profile_id)
                      SELECT p.workspace_id,b.id,p.persona_id,p.id FROM profiles p JOIN browser_identities b
                      USING(workspace_id,persona_id) WHERE b.name LIKE 'fleet-%%' RETURNING profile_id""").fetchall()
        db.execute("""INSERT INTO action_policies(workspace_id,persona_id,profile_id,action_type,version,
                          enabled,allowed_roles,approved_by) SELECT workspace_id,persona_id,id,'content.draft.create',
                          1,true,'{content}','user:5' FROM profiles WHERE handle LIKE 'fleet-%%'""")
    assert len(profiles) == 300 and len(identities) == 60
    # Use one actual request per identity; all other registered profiles remain idle.
    with pool.connection() as db:
        destinations = db.execute(
            """SELECT min(profile_id) AS profile_id FROM browser_profile_bindings
            WHERE identity_id = ANY(%s) GROUP BY identity_id ORDER BY identity_id""",
            ([r["id"] for r in identities],),
        ).fetchall()
    with ThreadPoolExecutor(max_workers=4) as clients:
        list(clients.map(lambda row: queued(who, row["profile_id"]), destinations))
    epoch = runtime.open_session(
        runtime.OpenSession(instance_id=uuid4(), expected_epoch=0), principal
    )["epoch"]
    runtime.heartbeat(
        runtime.Heartbeat(epoch=epoch, sequence=1, capabilities=["orbit_draft"]),
        principal,
    )
    poll = runs.Poll(epoch=epoch, identity_ids=[i["id"] for i in identities])

    def dispatch(identity):
        lease = runtime.acquire(
            runtime.Reservation(epoch=epoch, identity_id=identity, request_key=uuid4()),
            principal,
        )
        claim = runs.Claim(
            epoch=epoch,
            identity_id=identity,
            generation=lease["generation"],
            request_key=uuid4(),
            harness="load_fixture",
        )
        run = runs.claim(claim, principal)["run"]
        outcome = runs.execute(
            run["id"],
            runs.Fence(
                **claim.model_dump(include={"epoch", "identity_id", "generation"})
            ),
            principal,
        )
        runtime.stop(
            identity,
            lease["generation"],
            "stopped",
            runtime.Session(epoch=epoch),
            principal,
        )
        return outcome["action_status"], run["action_id"]

    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=4) as clients:
        finished = []
        for _ in range(15):
            ready = runs.ready(poll, principal)["ready"]
            assert len(ready) == 4
            finished.extend(clients.map(dispatch, ready))
    assert len({row[1] for row in finished}) == 60 and all(
        r[0] == "verified" for r in finished
    )
    assert not runs.ready(poll, principal)["ready"]
    print(
        f"300 profiles / 60 private drafts / 4 concurrent clients: {time.monotonic() - started:.2f}s"
    )


def test_device_timeout_once_and_invalid_database_text(workspace):
    from pydantic import ValidationError

    who, _, _, pool, host, _ = workspace
    with pytest.raises(ValidationError):
        runtime.HostIn(name="bad\0name", host_type="windows")
    with pytest.raises(ValidationError):
        runs.Progress(summary="bad\0checkpoint", next_step="ok", expected_revision=0)
    principal = {
        "workspace_id": who["workspace_id"],
        "host_id": host["id"],
        "credential_version": 1,
    }
    runtime.open_session(
        runtime.OpenSession(expected_epoch=0, instance_id=uuid4()), principal
    )
    with pool.connection() as db:
        db.execute(
            "UPDATE browser_hosts SET last_heartbeat=now()-interval '90 seconds'"
        )
        assert runtime.record_offline(db) == 1
        assert runtime.record_offline(db) == 0
    assert (
        runtime.open_session(
            runtime.OpenSession(expected_epoch=1, instance_id=uuid4()), principal
        )["epoch"]
        == 2
    )
    with pool.connection() as db:
        assert (
            db.execute(
                "SELECT count(*) n FROM browser_runtime_events WHERE kind='host.offline'"
            ).fetchone()["n"]
            == 1
        )
