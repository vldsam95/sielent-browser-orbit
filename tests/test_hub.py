from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Response

from social import domain as d
from social import hub, worker


def test_scoped_lifecycle_and_inbox(env):
    who, pid, aid, pool = env
    other = d.create_persona(d.PersonaIn(name="Other"), who)["id"]
    with pool.connection() as db:
        owner = db.execute(
            "INSERT INTO users(id,workspace_id,username,password_hash,role) VALUES(1,%s,'owner','unused','admin') RETURNING id",
            (who["workspace_id"],),
        ).fetchone()
    who = {**who, "user_id": owner["id"]}
    request = SimpleNamespace(cookies={}, headers={})
    code = hub.enroll(pid, who)["code"]

    def redeem():
        response = Response()
        try:
            hub.redeem(pid, hub.Code(code=code), request, response)
        except HTTPException as exc:
            assert exc.status_code == 403
            return None
        cookie = response.headers["set-cookie"]
        assert (
            "HttpOnly" in cookie and "Secure" in cookie and "SameSite=strict" in cookie
        )
        return cookie.split(";", 1)[0].split("=", 1)[1]

    with ThreadPoolExecutor(2) as pool2:
        tokens = list(pool2.map(lambda _: redeem(), range(2)))
    assert tokens.count(None) == 1
    request.cookies = {hub.COOKIE: next(x for x in tokens if x)}
    grant = hub.persona_access(request, pid)
    with pytest.raises(HTTPException):
        hub.persona_access(request, other)
    with pytest.raises(HTTPException):
        hub.owner(request)
    assert [p["id"] for p in hub.snapshot(grant, pid)["personas"]] == [pid]
    task = d.add_task(d.TaskIn(persona_id=pid, title="QA", kind="content"), who)
    hub.claim(pid, task["id"], grant)
    hub.complete(pid, task["id"], d.Outcome(result="Verified internal draft"), grant)
    source = hub.Observation(
        profile_id=aid,
        source_ref="item.12",
        url="https://example.org/a?token=hidden#q",
        excerpt="A question",
    )
    assert hub.observe(pid, source, grant) == hub.observe(pid, source, grant)
    result = hub.snapshot(grant, pid)
    assert (
        result["inbox"][0]["url"] == "https://example.org/a"
        and result["assets"][0]["coverage"] is None
    )
    hub.scan(pid, hub.Scan(profile_id=aid, coverage="partial"), grant)
    assert hub.snapshot(grant, pid)["assets"][0]["coverage"] == "partial"
    hub.resolve(pid, result["inbox"][0]["id"], grant)
    assert hub.snapshot(grant, pid)["personas"][0]["observed_open"] == 0
    with pytest.raises(HTTPException):
        hub.scan(
            other,
            hub.Scan(profile_id=aid, coverage="complete"),
            {**grant, "persona_id": other},
        )
    hub.revoke(pid, who)
    with pytest.raises(HTTPException):
        hub.persona_access(request, pid)


def test_binding_wiki_and_queue_only(env, monkeypatch):
    from uuid import UUID

    who, pid, aid, pool = env
    other = d.create_persona(d.PersonaIn(name="Other"), who)["id"]
    local_id = "184f45260d684a138401664661e14676"
    binding = hub.Binding(browser_id=local_id)
    assert binding.browser_id == UUID(hex=local_id)
    one = hub.bind(pid, binding, who)
    assert hub.bind(pid, binding, who) == one
    assert hub.snapshot(who, pid)["personas"][0]["browser_id"].hex == local_id
    with pytest.raises(HTTPException):
        hub.bind(other, binding, who)
    p2 = d.create_profile(
        who, d.ProfileIn(persona_id=pid, platform="blog", handle="qa-2")
    )
    with pool.connection() as db:
        assert (
            db.execute(
                "SELECT count(*) AS n FROM browser_profile_bindings WHERE identity_id=%s",
                (one["id"],),
            ).fetchone()["n"]
            == 2
        )
    page = d.WikiIn(title="Focus", body="Source notes", source="owner", revision=0)
    hub.global_wiki("focus", page, who)
    with pytest.raises(HTTPException):
        hub.global_wiki("focus", page, who)
    assert hub.snapshot(who)["global_wiki"][0]["revision"] == 1
    assert not hub.snapshot(who, pid)["global_wiki"]
    monkeypatch.setenv("ORBIT_HQ_MODE", "1")
    monkeypatch.setattr(worker, "connect", pool.connection)
    monkeypatch.setattr(
        worker, "claim_one", lambda: pytest.fail("External dispatch reached")
    )
    worker.tick()
    assert hub.snapshot(who)["worker"]["healthy"]


def test_task_block_asset_and_review(env):
    who, pid, aid, pool = env
    with pool.connection() as db:
        db.execute(
            "INSERT INTO users(id,workspace_id,username,password_hash,role) VALUES(5,%s,'owner','unused','admin')",
            (who["workspace_id"],),
        )
    other = d.create_persona(d.PersonaIn(name="Other"), who)["id"]
    scoped = {**who, "persona_id": pid}
    with pytest.raises(HTTPException):
        hub.plan(
            other, hub.PlannedTask(title="Foreign", kind="content", profile_id=aid), who
        )
    task = hub.plan(
        pid,
        hub.PlannedTask(title="Write", kind="content", profile_id=aid, priority=3),
        who,
    )
    hub.claim(pid, task["id"], scoped)
    hub.block(pid, task["id"], hub.Block(reason="Needs owner"), scoped)
    with pytest.raises(HTTPException):
        hub.claim(pid, task["id"], scoped)
    hub.unblock(pid, task["id"], who)
    assert hub.claim(pid, task["id"], scoped)["status"] == "claimed"
    draft = hub.propose(
        pid, d.DraftIn(profile_id=aid, title="Draft", body="Private preview"), scoped
    )
    hub.review(pid, draft["id"], hub.DraftReview(revision=1), who)
    assert hub.snapshot(who, pid)["drafts"][0]["reviewed"]
    with pool.connection() as db:
        db.execute(
            "UPDATE drafts SET body='Updated',revision=2 WHERE id=%s", (draft["id"],)
        )
    assert not hub.snapshot(who, pid)["drafts"][0]["reviewed"]
    with pytest.raises(HTTPException):
        hub.review(pid, draft["id"], hub.DraftReview(revision=1), who)


def test_pause_and_runtime_boundaries(env, monkeypatch):
    from fastapi.testclient import TestClient

    from social import agents, main

    who, pid, aid, pool = env
    task = hub.plan(
        pid, hub.PlannedTask(title="Paused task", kind="content", profile_id=aid), who
    )
    for pause, args in (
        (hub.pause_workspace, ()),
        (hub.pause_persona, (pid,)),
        (hub.pause_asset, (pid, aid)),
    ):
        pause(*args, hub.Pause(paused=True), who)
        with pytest.raises(HTTPException):
            d.claim_task(who, task["id"])
        pause(*args, hub.Pause(paused=False), who)
    monkeypatch.setenv("PUBLIC_ORIGIN", "https://orbit.invalid")
    monkeypatch.setenv("ORBIT_HQ_MODE", "1")
    assert not agents.enabled_tool("request_action")
    client = TestClient(main.app)
    for path in (
        "/runtime/v1/runs/claim",
        "/runtime/v1/leases/acquire",
        "/api/actions",
        "/api/drafts/1/approve",
    ):
        assert (
            client.post(
                path, headers={"Origin": "https://orbit.invalid"}, json={}
            ).status_code
            == 403
        )
    assert client.post("/api/v2/personas/1/enroll").status_code == 403


def test_coordinator_has_no_owner_operations(env, monkeypatch):
    import asyncio
    import json

    from social import agents, workspace_mcp

    who, pid, aid, pool = env
    with pool.connection() as db:
        db.execute(
            "INSERT INTO users(id,workspace_id,username,password_hash,role) VALUES(1,%s,'owner','unused','admin')",
            (who["workspace_id"],),
        )
    who = {**who, "user_id": 1}
    monkeypatch.setattr(agents, "connect", pool.connection)
    monkeypatch.setenv("ORBIT_HQ_MODE", "1")
    key = agents.issue_key(
        agents.WorkspaceKeyInput(role="hq_coordinator", name="QA local coordinator"),
        who,
    )
    principal = agents.authenticate("Bearer " + json.loads(key.body)["key"])
    assert (
        asyncio.run(workspace_mcp.dispatch("get_hq_brief", principal, {}))["version"]
        == 2
    )
    with pytest.raises(HTTPException):
        asyncio.run(
            workspace_mcp.dispatch(
                "workspace_execute", principal, {"operation": "agents.issue_key"}
            )
        )
    assert (
        agents.persona_call(
            principal, "context", {"acting_persona_id": pid, "acting_role": "monitor"}
        )["personas"][0]["id"]
        == pid
    )


def test_large_portfolio_and_pagination(env):
    import time

    who, pid, aid, pool = env
    with pool.connection() as db:
        db.execute(
            "INSERT INTO personas(workspace_id,name,kind) SELECT %s,'QA-'||n,'brand' FROM generate_series(2,50) n",
            (who["workspace_id"],),
        )
        db.execute(
            """INSERT INTO profiles(workspace_id,persona_id,platform,handle)
            SELECT p.workspace_id,p.id,'blog','fixture-'||p.id||'-'||n
            FROM personas p CROSS JOIN generate_series(1,5) n WHERE p.id<>%s OR n<>1""",
            (pid,),
        )
        db.execute("""INSERT INTO tasks(workspace_id,persona_id,kind,title)
            SELECT p.workspace_id,p.id,'content','Task '||n FROM personas p CROSS JOIN generate_series(1,200) n""")
    start = time.perf_counter()
    snapshot = hub.snapshot(who, limit=20)
    print(
        f"HQ snapshot for 50 personas / 250 assets / 10000 tasks: {time.perf_counter() - start:.3f}s"
    )
    assert len(snapshot["personas"]) == 20 and snapshot["totals"]["ready"] == 10000
    assert hub.snapshot(who, limit=20, offset=40)["totals"] == snapshot["totals"]
    assert hub.snapshot(who, pid)["totals"]["ready"] == 200
