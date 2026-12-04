"""Exercise isolated real PostgreSQL transactions. Test database name must end in _qa or _test."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

from fastapi import HTTPException
from pydantic import ValidationError
import pytest

from social import domain as d


def parallel(fn, n=12):
    def timed(i):
        try:
            return fn(i)
        except HTTPException as exc:
            return exc.status_code

    with ThreadPoolExecutor(max_workers=min(n, 12)) as threads:
        return list(threads.map(timed, range(n)))


def test_draft_duplicate_scope_wiki(env):
    who, pid, profile, pool = env
    agent = {**who, "agent_id": 6, "persona_id": pid}
    data = d.DraftIn(profile_id=profile, title="title", body="body", request_key="same")
    submitted = parallel(lambda _: d.create_draft(agent, data)["id"])
    assert len(set(submitted)) == 1
    with pytest.raises(HTTPException, match="409"):
        d.create_draft(agent, data.model_copy(update={"body": "other"}))
    other = d.create_persona(d.PersonaIn(name="second"), who)["id"]
    with pytest.raises(HTTPException, match="404"):
        d.create_draft({**agent, "persona_id": other}, data)
    assert not d.list_events({**who, "workspace_id": -1})
    assert not d.list_drafts({**who, "persona_id": other})
    assert [p["id"] for p in d.list_personas(agent)] == [pid]
    assert [p["id"] for p in d.list_profiles(agent)] == [profile]
    wiki = lambda body, revision: d.WikiIn(
        title="Brief", body=body, source="Client brief v1", revision=revision
    )
    d.put_wiki(pid, "voice", wiki("old", 0), who)
    result = parallel(lambda i: d.put_wiki(pid, "voice", wiki(str(i), 1), who))
    assert result.count(409) == 11
    assert len(d.wiki_history(pid, "voice", 100, 0, who)) == 2
    assert d.list_wiki(agent, q="old") == []
    assert len(d.list_wiki(agent, q="brief")) == 1
    assert str(pid).encode() in d.export_context(pid, who).body


def test_task_lease_race_and_permissions(env):
    who, pid, _, pool = env
    task = d.add_task(d.TaskIn(persona_id=pid, kind="reply", title="Question"), who)[
        "id"
    ]
    agent = lambda n: {**who, "persona_id": pid, "agent_id": n, "agent_kind": "reply"}
    result = parallel(lambda i: d.claim_task(agent(i), task))
    won = [row for row in result if isinstance(row, dict)]
    assert len(won) == 1
    winner = int(won[0]["owner"].split(":")[1])
    with pytest.raises(HTTPException, match="404"):
        d.claim_task({**agent(winner), "agent_kind": "content"}, task)
    with pool.connection() as c:
        c.execute(
            "UPDATE tasks SET lease_until=now()-interval '1 minute' WHERE id=%s",
            (task,),
        )
    with pytest.raises(HTTPException, match="409"):
        d.finish_task(agent(winner), task, "Stale")
    d.claim_task(agent(90), task)
    assert d.finish_task(agent(90), task, "Verified")["status"] == "done"
    assert d.finish_task(agent(90), task, "Verified")["status"] == "done"
    assert [e["kind"] for e in d.list_events(who)].count("task.completed") == 1


def worker_in(env, monkeypatch):
    from social import worker

    monkeypatch.setattr(worker, "connect", env[3].connection)
    return worker


def test_manual_schedule_followup_and_reschedule(env, monkeypatch):
    who, pid, profile, _ = env
    worker = worker_in(env, monkeypatch)
    data = d.DraftIn(profile_id=profile, title="title", body="body", follow_up=True)
    draft = d.create_draft(who, data)
    due = datetime.now(timezone.utc) - timedelta(seconds=1)
    first = d.Approval(revision=1, scheduled_at=due)
    d.approve(draft["id"], first, who)
    revised = d.edit_draft(
        draft["id"],
        d.DraftEdit(**data.model_dump(exclude={"request_key"}), revision=1),
        who,
    )
    assert revised["status"] == "draft" and revised["approved_by"] is None
    with pytest.raises(HTTPException, match="409"):
        d.approve(draft["id"], first, who)
    assert worker.tick() is False
    d.approve(draft["id"], d.Approval(revision=2, scheduled_at=due), who)
    assert d.calendar(20, 0, who)[0]["status"] == "scheduled"
    assert sum(parallel(lambda _: worker.tick(), 6)) == 1
    assert d.list_drafts(who)[0]["status"] == "manual"
    url = d.LinkIn(url="https://example.org/manual-receipt")
    result = parallel(lambda _: d.complete_manual(draft["id"], url, who)["status"])
    assert set(result) == {"published"}
    assert len(d.list_tasks(who)) == 1
    assert [e["kind"] for e in d.list_events(who)].count("post.published") == 1
    assert d.metrics(who)["published"] == 1


def test_lost_receipt_never_republished(env, monkeypatch):
    who, pid, _, pool = env
    worker = worker_in(env, monkeypatch)
    pr = d.create_profile(
        who, d.ProfileIn(persona_id=pid, platform="tumblr", handle="qa")
    )
    draft = d.create_draft(
        who, d.DraftIn(profile_id=pr["id"], title="Title", body="Body")
    )
    d.approve(
        draft["id"],
        d.Approval(revision=1, scheduled_at=datetime.now(timezone.utc)),
        who,
    )
    fake = Mock(side_effect=TimeoutError)
    monkeypatch.setattr(worker, "publish_tumblr", fake)
    assert worker.tick()
    assert d.list_drafts(who)[0]["status"] == "uncertain"
    assert worker.tick() is False
    assert fake.call_count == 1
    with pytest.raises(HTTPException, match="409"):
        d.cancel(draft["id"], who)


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com",
        "https://a:b@example.org",
        "javascript:alert(1)",
        "https://bad path",
        "https://good.example\\@bad.example",
    ],
)
def test_invalid_urls(url):
    with pytest.raises(ValidationError):
        d.LinkIn(url=url)


def test_malformed():
    with pytest.raises(ValidationError):
        d.Approval(revision=1, scheduled_at="2026-11-26T13:00:00")
    with pytest.raises(ValidationError):
        d.PersonaIn(name="\x00", kind="ai")


def test_rate_limit_and_crashed_dispatch(env, monkeypatch):
    who, pid, profile, pool = env
    worker = worker_in(env, monkeypatch)
    from social.connectors import PublishError

    pr = d.create_profile(
        who, d.ProfileIn(persona_id=pid, platform="tumblr", handle="qa")
    )
    draft = d.create_draft(
        who, d.DraftIn(profile_id=pr["id"], title="Title", body="Body")
    )
    d.approve(
        draft["id"],
        d.Approval(revision=1, scheduled_at=datetime.now(timezone.utc)),
        who,
    )
    fake = Mock(side_effect=PublishError("retry", "quota", 1200))
    monkeypatch.setattr(worker, "publish_tumblr", fake)
    assert worker.tick()
    actual = d.list_drafts(who)[0]
    assert actual["status"] == "scheduled" and actual["next_attempt"] > datetime.now(
        timezone.utc
    ) + timedelta(minutes=19)
    assert not worker.tick()
    with pool.connection() as c:
        c.execute("UPDATE drafts SET next_attempt=now() WHERE id=%s", (draft["id"],))
    assert worker.claim_one()["draft"]["status"] == "publishing"
    with pool.connection() as c:
        c.execute(
            "UPDATE drafts SET started_at=now()-interval '11 minutes' WHERE id=%s",
            (draft["id"],),
        )
    assert not worker.tick()
    assert d.list_drafts(who)[0]["status"] == "uncertain"
    assert fake.call_count == 1


def test_audience_metrics_revision_and_nulls(env):
    who, pid, profile, pool = env
    data = d.InsightIn(
        profile_id=profile,
        period_start="2024-05-01",
        period_end="2024-05-31",
        views=0,
        source_url="https://example.org/report/24",
    )
    out = parallel(lambda _: d.save_insight(data, who)["id"])
    assert len(set(out)) == 1
    first = d.insights(profile, 100, 0, who)[0]
    assert first["views"] == 0 and first["followers"] is None
    with pytest.raises(HTTPException, match="409"):
        d.save_insight(data.model_copy(update={"views": 12}), who)
    second = d.save_insight(data.model_copy(update={"views": 12, "revision": 1}), who)
    assert second["revision"] == 2
    assert [s["views"] for s in d.insights(profile, 100, 0, who)] == [12]
    assert not d.insights(profile, 100, 0, {**who, "workspace_id": -1})
    with pytest.raises(ValidationError):
        d.InsightIn(**{**data.model_dump(), "views": None})
    with pytest.raises(ValidationError):
        d.InsightIn(**{**data.model_dump(), "period_start": "2030-01-01"})


def test_parallel_draft_queue_and_indexed_pages(env):
    """240 submissions across 12 clients, 120 unique drafts, then six dispatchers."""
    who, pid, profile, pool = env
    n = 120
    from time import monotonic

    start = monotonic()

    def submit(i):
        key = i % n
        return d.create_draft(
            who,
            d.DraftIn(
                profile_id=profile,
                title=f"Post {key}",
                body="body",
                request_key=str(key),
            ),
        )["id"]

    ids = parallel(submit, n * 2)
    assert all(type(x) is int for x in ids) and len(set(ids)) == n
    assert d.metrics(who)["drafts"] == n
    page1 = d.list_drafts(who, 50, 0)
    page2 = d.list_drafts(who, 50, 50)
    assert not ({p["id"] for p in page1} & {p["id"] for p in page2})
    assert len(d.list_drafts(who, 50, 100)) == 20
    from social import worker
    from unittest.mock import patch

    with pool.connection() as c:
        c.execute(
            """UPDATE drafts SET status='scheduled',approved_by=5,scheduled_at=now(),next_attempt=now()
                  WHERE workspace_id=%s""",
            (who["workspace_id"],),
        )

    def consume(_):
        count = 0
        while worker.tick():
            count += 1
        return count

    with patch.object(worker, "connect", pool.connection):
        assert sum(parallel(consume, 6)) == n
    assert d.metrics(who)["manual"] == n
    with pool.connection() as c:
        assert (
            c.execute(
                "SELECT COUNT(*) AS n FROM events WHERE kind='post.manual'"
            ).fetchone()["n"]
            == n
        )
    print(f"240 submissions, 120 deliveries in {monotonic() - start:.2f}s")


def test_wordpress_grant_and_delivery(env, monkeypatch):
    """Mock the provider only. Real SQL records, encrypted token and worker dispatch."""
    from cryptography.fernet import Fernet
    import httpx
    from social import wordpress as wp
    from social import connectors

    who, pid, _, pool = env
    worker = worker_in(env, monkeypatch)
    monkeypatch.setattr(wp, "connect", pool.connection)
    monkeypatch.setenv("VAULT_KEY", Fernet.generate_key().decode())
    profile = d.create_profile(
        who,
        d.ProfileIn(
            persona_id=pid,
            platform="wordpress",
            handle="editor",
            url="https://qa-example.wordpress.com/",
        ),
    )
    host = "qa-example.wordpress.com"
    auth = {
        "access_token": "unit-token",
        "blog_id": "123",
        "blog_url": "https://" + host,
        "token_type": "bearer",
    }

    def response(method, status, body):
        return httpx.Response(
            status, json=body, request=httpx.Request(method, wp.ORIGIN)
        )

    def site_check(url, **kw):
        assert url == wp.ORIGIN + "/rest/v1.1/sites/123"
        assert kw["headers"]["Authorization"] == "Bearer unit-token"
        return response(
            "GET",
            200,
            {
                "ID": 123,
                "URL": "https://" + host,
                "capabilities": {"publish_posts": True},
            },
        )

    monkeypatch.setattr(wp.httpx, "get", site_check)
    assert wp.verify(auth, profile) == (host, "123")
    with pytest.raises(HTTPException, match="409"):
        wp.verify({**auth, "blog_url": "https://other.wordpress.com"}, profile)
    from starlette.requests import Request
    from urllib.parse import parse_qs, urlsplit

    monkeypatch.setattr(connectors, "connect", pool.connection)
    monkeypatch.setenv("PUBLIC_ORIGIN", "https://qa.invalid")
    with pool.connection() as c:
        c.execute(
            "INSERT INTO users(id,workspace_id,username,password_hash,role) VALUES(%s,%s,'qa','dummy','admin')",
            (who["user_id"], who["workspace_id"]),
        )
    request = Request(
        {
            "type": "http",
            "headers": [(b"cookie", (connectors.cookie + "=qa-session").encode())],
        }
    )
    connectors.configure(
        "wordpress",
        connectors.AppData(client_id="qa-app", client_secret="unit-secret"),
        who,
    )
    start = connectors.start(profile["id"], request, who)
    parsed = urlsplit(start["url"])
    q = parse_qs(parsed.query)
    assert parsed.hostname == "public-api.wordpress.com" and q["blog"] == [host]
    assert "client_secret" not in q

    def exchange(url, **kw):
        assert url == wp.OAUTH[1]
        assert kw["data"]["grant_type"] == "authorization_code"
        assert kw["data"]["client_secret"] == "unit-secret"
        return response("POST", 200, auth)

    monkeypatch.setattr(wp.httpx, "post", exchange)
    state = q["state"][0]
    redirect = connectors.callback("wordpress", request, state, "qa-code", who)
    assert redirect.status_code == 303
    assert connectors.status(profile["id"], who)["connected"] is True
    with pytest.raises(HTTPException, match="400"):
        connectors.callback("wordpress", request, state, "qa-code", who)

    def accept(url, **kw):
        assert url == wp.ORIGIN + "/rest/v1.1/sites/123/posts/new"
        assert kw["data"]["content"] == "<p>&lt;img&gt;<br>Body</p>"
        return response(
            "POST",
            200,
            {
                "ID": 42,
                "site_ID": 123,
                "URL": "https://" + host + "/42",
                "status": "publish",
            },
        )

    monkeypatch.setattr(wp.httpx, "post", accept)
    draft = d.create_draft(
        who, d.DraftIn(profile_id=profile["id"], title="Title", body="<img>\nBody")
    )
    d.approve(
        draft["id"],
        d.Approval(revision=1, scheduled_at=datetime.now(timezone.utc)),
        who,
    )
    assert worker.tick()
    assert d.list_drafts(who)[0]["url"] == "https://" + host + "/42"
    for status, want in [
        (429, "retry"),
        (403, "manual"),
        (503, "uncertain"),
        (200, "uncertain"),
    ]:
        monkeypatch.setattr(
            wp.httpx, "post", lambda *a, **kw: response("POST", status, {})
        )
        with pytest.raises(connectors.PublishError) as exc:
            wp._send(auth, {"remote_id": "123", "identity": host}, draft)
        assert exc.value.status == want


def test_internal_schedules_and_relationships(env, monkeypatch):
    from social import automation as a

    who, pid, profile, pool = env
    monkeypatch.setattr(a, "connect", pool.connection)
    worker = worker_in(env, monkeypatch)
    second = d.create_profile(
        who, d.ProfileIn(persona_id=pid, platform="medium", handle="other")
    )["id"]
    rel = a.RelationIn(
        source_profile_id=second,
        target_profile_id=profile,
        kind="editorial",
        note="Source",
    )
    row = a.add_relationship(rel, who)
    assert row["source_profile_id"] == min(second, profile)
    assert a.add_relationship(rel, who)["id"] == row["id"]
    assert (
        a.edit_relationship(
            row["id"], a.RelationEdit(kind="shared_owner", note="New", revision=1), who
        )["revision"]
        == 2
    )
    with pytest.raises(HTTPException, match="409"):
        a.edit_relationship(
            row["id"], a.RelationEdit(kind="editorial", note="stale", revision=1), who
        )
    with pytest.raises(HTTPException, match="422"):
        a.add_relationship(rel.model_copy(update={"source_profile_id": profile}), who)
    foreign = {**who, "workspace_id": -1}
    assert a.relationships(100, 0, foreign) == []
    assert a.remove_relationship(row["id"], foreign)["ok"]
    assert len(a.relationships(100, 0, who)) == 1
    assert a.remove_relationship(row["id"], who)["ok"]
    assert a.relationships(100, 0, who) == []
    assert d.list_drafts(who) == [] and d.list_tasks(who) == []
    past = datetime.now(timezone.utc) - timedelta(days=16, minutes=5)
    cfg = a.ScheduleIn(
        persona_id=pid,
        kind="content",
        title="Recurring brief",
        frequency="daily",
        next_run_at=past,
        timezone="Europe/Berlin",
    )
    new = a.add_schedule(cfg, who)
    assert a.add_schedule(cfg, who)["id"] == new["id"]
    with pytest.raises(HTTPException, match="404"):
        a.pause(new["id"], foreign)
    assert sum(parallel(lambda _: worker.tick(), 8)) == 1
    tasks = d.list_tasks(who)
    assert len(tasks) == 1 and tasks[0]["schedule_id"] == new["id"]
    now = datetime.now(timezone.utc)
    assert now - timedelta(days=1) <= tasks[0]["scheduled_for"] <= now
    scheduled = a.schedules(10, 0, who)[0]
    assert (
        scheduled["next_run_at"] > now
        and now + timedelta(days=2) > scheduled["next_run_at"]
    )
    assert not a.pause(new["id"], who)["active"]
    with pool.connection() as c:
        c.execute(
            "UPDATE task_schedules SET next_run_at=%s WHERE id=%s", (past, new["id"])
        )
    assert not worker.tick()
    resumed = a.resume(new["id"], who)
    assert resumed["active"] and resumed["next_run_at"] > now
    assert not worker.tick() and len(d.list_tasks(who)) == 1


def test_dst_and_weekly_wall_clock():
    from social.automation import occurrence_window

    parse = datetime.fromisoformat
    spring = {
        "timezone": "Europe/Berlin",
        "frequency": "daily",
        "anchor": parse("2026-03-27T01:30:00+00:00"),
    }
    last, future = occurrence_window(spring, parse("2026-03-29T02:00:00+00:00"))
    assert last == parse("2026-03-29T01:30:00+00:00")
    assert future == parse("2026-03-30T00:30:00+00:00")
    autumn = {
        "timezone": "Europe/Berlin",
        "frequency": "weekly",
        "anchor": parse("2026-10-18T00:30:00+00:00"),
    }
    last, future = occurrence_window(autumn, parse("2026-10-25T00:45:00+00:00"))
    assert last == parse("2026-10-25T00:30:00+00:00")
    assert future == parse("2026-11-01T01:30:00+00:00")


def test_housekeeping_keeps_current_logins(env):
    from social.automation import clean_expired

    _, _, _, pool = env
    with pool.connection() as c:
        c.execute("""INSERT INTO login_limits(ip,started_at,blocked_until) VALUES
          ('192.0.2.1',now()-interval '3 days',NULL),('192.0.2.2',now(),NULL),
          ('192.0.2.3',now()-interval '3 days',now()+interval '1 hour')""")
        clean_expired(c)
        keep = c.execute(
            "SELECT host(ip) AS ip FROM login_limits ORDER BY ip"
        ).fetchall()
        assert [x["ip"] for x in keep] == ["192.0.2.2", "192.0.2.3"]
        c.execute(
            "UPDATE login_limits SET started_at=now()-interval '3 days' WHERE ip='192.0.2.2'"
        )
        clean_expired(c)
        assert c.execute("SELECT count(*) AS n FROM login_limits").fetchone()["n"] == 2


def test_absent_receipt_needs_new_approval(env):
    who, persona, profile, pool = env
    draft = d.create_draft(who, d.DraftIn(profile_id=profile, title="QA", body="draft"))
    with pool.connection() as c:
        c.execute("UPDATE drafts SET status='uncertain' WHERE id=%s",(draft["id"],))
    review = d.DeliveryReview(revision=draft["revision"], evidence="Owner checked the blog at 12:00 UTC")
    returned = d.confirm_absent(draft["id"], review, who)
    assert (returned["status"], returned["approved_by"], returned["revision"]) == ("draft", None, draft["revision"]+1)
    with pytest.raises(HTTPException, match="409"):
        d.confirm_absent(draft["id"], review, who)


def test_event_cursor_exact_page_size_and_scope(env):
    who, persona, _, pool = env
    with pool.connection() as c:
        c.execute("DELETE FROM events")
        c.execute(
            """INSERT INTO users(id,workspace_id,username,password_hash,role)
                     VALUES(%s,%s,'Event author','unused','admin')""",
            (who["user_id"], who["workspace_id"]),
        )
        c.execute(
            """INSERT INTO events(workspace_id,persona_id,kind,entity_id,detail,author)
                     SELECT %s,%s,'test.event',n,'event','user:'||%s FROM generate_series(1,130) n""",
            (who["workspace_id"], persona, str(who["user_id"])),
        )
    first = d.events_page(who=who)
    assert len(first["items"]) == 65
    assert first["items"][0]["author_name"] == "Event author"
    assert first["items"][0]["persona_name"] == "QA persona"
    with pool.connection() as c:
        d.event(c, who["workspace_id"], persona, "test.event", 131, "new", "scheduler")
    last = d.events_page(before=int(first["next_cursor"]), who=who)
    assert len(last["items"]) == 65 and last["next_cursor"] is None
    assert [e["entity_id"] for e in first["items"] + last["items"]] == list(
        range(130, 0, -1)
    )
    assert d.events_page(who={**who, "workspace_id": -1}) == {
        "items": [],
        "next_cursor": None,
    }
