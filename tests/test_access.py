"""Cookie sessions, external identity binding and delivery recovery on an isolated QA schema."""

from urllib.parse import parse_qs, urlsplit
from datetime import timedelta
import base64
import json
import time
import httpx
import pytest
from fastapi.testclient import TestClient
from social import auth, connectors as co, login_challenge
from social.main import app


@pytest.fixture
def api(env, monkeypatch):
    who, persona, _, pool = env
    monkeypatch.setenv("PUBLIC_ORIGIN", "https://testserver")
    monkeypatch.setattr(auth, "connect", pool.connection)
    monkeypatch.setattr(co, "connect", pool.connection)
    with pool.connection() as c:
        c.execute(
            "INSERT INTO users(workspace_id,username,password_hash,role) VALUES(%s,'admin',%s,'admin')",
            (who["workspace_id"], auth.hasher.hash("qa-test-password")),
        )
    client = TestClient(
        app, base_url="https://testserver", headers={"Origin": "https://testserver"}
    )
    yield client, who["workspace_id"], persona, pool
    client.close()


def login_fields(client, username="admin", password="qa-test-password"):
    challenge = client.get("/api/login-challenge")
    assert challenge.is_success and challenge.headers["cache-control"] == "no-store"
    token = challenge.json()["token"]
    _, answer, _ = json.loads(login_challenge.cipher().decrypt(token.encode()))
    return {
        "username": username,
        "password": password,
        "challenge_token": token,
        "challenge_answer": answer,
    }


def sign_in(client):
    r = client.post("/api/login", json=login_fields(client))
    assert r.status_code == 200, r.text
    return r


def test_brute_force_boundary(api):
    client, wid, pid, pool = api
    for i in range(10):
        assert (
            client.post(
                "/api/login", json=login_fields(client, password="bad")
            ).status_code
            == 401
        )
    assert client.post("/api/login", json=login_fields(client)).status_code == 429
    with pool.connection() as c:
        delay = c.execute(
            "SELECT blocked_until-now() AS remaining FROM login_limits"
        ).fetchone()["remaining"]
        assert timedelta(minutes=119) < delay <= timedelta(hours=2)
        c.execute("UPDATE login_limits SET blocked_until=now()-interval '1 second'")
    assert "HttpOnly" in sign_in(client).headers["set-cookie"]


def test_numeric_challenge_binding_expiry_and_replay(api):
    client, _, _, pool = api
    plain = {"username": "admin", "password": "qa-test-password"}
    r = client.post("/api/login", json=plain)
    assert r.status_code == 401 and not r.cookies
    challenge = client.get("/api/login-challenge").json()
    assert set(challenge) == {"token", "image"}
    assert base64.b64decode(challenge["image"].split(",")[1]).startswith(b"\x89PNG")
    issued = login_fields(client)
    wrong = "00000" if issued["challenge_answer"] != "00000" else "11111"
    assert (
        client.post(
            "/api/login", json={**issued, "challenge_answer": wrong}
        ).status_code
        == 401
    )
    assert client.post("/api/login", json=issued).status_code == 401
    # Another textual encoding of the same encrypted challenge is still spent.
    assert (
        client.post(
            "/api/login",
            json={**issued, "challenge_token": issued["challenge_token"] + "="},
        ).status_code
        == 401
    )
    fresh = login_fields(client)
    raw = login_challenge.cipher().decrypt(fresh["challenge_token"].encode())
    expired = (
        login_challenge.cipher()
        .encrypt_at_time(raw, int(time.time()) - login_challenge.TTL_SECONDS - 5)
        .decode()
    )
    assert (
        client.post(
            "/api/login", json={**fresh, "challenge_token": expired}
        ).status_code
        == 401
    )
    foreign = login_challenge.issue("192.0.2.44")
    _, foreign_answer, _ = json.loads(
        login_challenge.cipher().decrypt(foreign["token"].encode())
    )
    assert (
        client.post(
            "/api/login",
            json={
                **plain,
                "challenge_token": foreign["token"],
                "challenge_answer": foreign_answer,
            },
        ).status_code
        == 401
    )
    valid = login_fields(client)
    assert client.post("/api/login", json=valid).status_code == 200
    assert client.post("/api/login", json=valid).status_code == 401
    with pool.connection() as c:
        c.execute(
            "UPDATE login_challenge_uses SET expires_at=now()-interval '1 second'"
        )
        from social.automation import clean_expired

        clean_expired(c)
        assert (
            c.execute("SELECT count(*) AS total FROM login_challenge_uses").fetchone()[
                "total"
            ]
            == 0
        )


def test_session_origin_roles_and_rotation(api):
    client, wid, pid, pool = api
    assert client.get("/api/providers").status_code == 401
    assert (
        client.post(
            "/api/login", json={}, headers={"Origin": "https://elsewhere.test"}
        ).status_code
        == 403
    )
    first = sign_in(client)
    old = first.cookies.get(auth.cookie)
    assert all(
        k in first.headers["set-cookie"]
        for k in ("Secure", "HttpOnly", "SameSite=lax", "Path=/")
    )
    assert (
        client.post(
            "/api/users",
            json={
                "username": "reader",
                "password": "private-test-password",
                "role": "viewer",
            },
        ).status_code
        == 201
    )
    assert (
        client.post(
            "/api/password",
            json={
                "current_password": "qa-test-password",
                "new_password": "new-qa-password1",
            },
        ).status_code
        == 200
    )
    assert (
        client.get("/api/me", headers={"Cookie": auth.cookie + "=" + old}).status_code
        == 401
    )
    assert client.post("/api/logout", json={}).status_code == 200
    client.post(
        "/api/login", json=login_fields(client, "reader", "private-test-password")
    )
    assert client.get("/api/agent-keys").status_code == 403
    assert (
        client.post(
            "/api/personas", json={"name": "denied", "kind": "brand"}
        ).status_code
        == 403
    )
    assert client.put(
        "/api/personas/1/wiki/page", json={"password": "sensitive"}
    ).status_code in (403, 422)


def setup_tumblr(client, wid, pid, pool):
    sign_in(client)
    with pool.connection() as c:
        profile = c.execute(
            "INSERT INTO profiles(workspace_id,persona_id,platform,handle) VALUES(%s,%s,'tumblr','qatest') RETURNING id",
            (wid, pid),
        ).fetchone()
    r = client.post(
        "/api/providers/tumblr",
        json={"client_id": "qa", "client_secret": "private-test-client-secret"},
    )
    assert r.status_code == 200
    start = client.post("/api/connections/%s/start" % profile["id"], json={}).json()[
        "url"
    ]
    return profile, parse_qs(urlsplit(start).query)["state"][0]


def test_oauth_and_receipt(api, monkeypatch):
    client, wid, pid, pool = api
    profile, state = setup_tumblr(client, wid, pid, pool)

    # Outbound token, identity and publish calls are simulated.
    def response(body, status=200):
        return httpx.Response(
            status, json=body, request=httpx.Request("POST", "https://provider.test/")
        )

    monkeypatch.setattr(
        co,
        "exchange",
        lambda *args: response(
            dict(
                access_token="private-test-access",
                refresh_token="private-test-refresh",
                scope="basic write offline_access",
                expires_in=3600,
            )
        ),
    )
    monkeypatch.setattr(
        co.httpx,
        "get",
        lambda *args, **kwargs: response(
            {"response": {"user": {"blogs": [{"name": "qatest", "uuid": "blog-id"}]}}}
        ),
    )
    path = "/api/oauth/tumblr/callback"
    assert (
        client.get(path, params={"state": "wrong", "code": "code"}).status_code == 400
    )
    assert (
        client.get(
            path, params={"state": state, "code": "code"}, follow_redirects=False
        ).status_code
        == 303
    )
    assert client.get(path, params={"state": state, "code": "code"}).status_code == 400
    st = client.get("/api/connections/%s" % profile["id"])
    assert st.json()["connected"] and "private-test" not in st.text
    with pool.connection() as c:
        assert b"private-test" not in bytes(
            c.execute("SELECT tokens FROM connections").fetchone()["tokens"]
        )
        assert b"private-test" not in bytes(
            c.execute("SELECT secret FROM provider_apps").fetchone()["secret"]
        )
    monkeypatch.setattr(
        co.httpx,
        "post",
        lambda *args, **kwargs: response({"response": {"id": "125"}}, 201),
    )
    assert (
        co.publish_tumblr(wid, profile, {"title": "qa", "body": "test"})
        == "https://www.tumblr.com/qatest/125"
    )
    monkeypatch.setattr(co.httpx, "post", lambda *args, **kwargs: response({}, 503))
    with pytest.raises(co.PublishError) as err:
        co.publish_tumblr(wid, profile, {"title": "qa", "body": "test"})
    assert err.value.status == "uncertain"
    client.post("/api/connections/%s/disconnect" % profile["id"], json={})
    assert not client.get("/api/connections/%s" % profile["id"]).json()["connected"]


def test_disconnect_invalidates_oauth(api):
    client, wid, pid, pool = api
    profile, state = setup_tumblr(client, wid, pid, pool)
    assert (
        client.post(
            "/api/connections/%s/disconnect" % profile["id"], json={}
        ).status_code
        == 200
    )
    assert (
        client.get(
            "/api/oauth/tumblr/callback", params={"state": state, "code": "code"}
        ).status_code
        == 400
    )


def test_google_identity_requires_matching_email(api, monkeypatch):
    client, wid, pid, pool = api
    sign_in(client)
    with pool.connection() as c:
        profile = c.execute(
            "INSERT INTO profiles(workspace_id,persona_id,platform,handle) VALUES(%s,%s,'gmail','operator@example.test') RETURNING id",
            (wid, pid),
        ).fetchone()
    client.post(
        "/api/providers/google",
        json={"client_id": "qa", "client_secret": "qa-auth-secret"},
    )
    base = "/api/connections/" + str(profile["id"])

    def begin():
        query = parse_qs(
            urlsplit(client.post(base + "/start", json={}).json()["url"]).query
        )
        assert query["code_challenge_method"] == ["S256"]
        assert query["scope"] == ["openid email"]
        return query["state"][0]

    def result(payload):
        return httpx.Response(
            200, json=payload, request=httpx.Request("GET", "https://provider.test/")
        )

    monkeypatch.setattr(
        co, "exchange", lambda *args: result({"access_token": "test-only"})
    )
    monkeypatch.setattr(
        co.httpx,
        "get",
        lambda *args, **kwargs: result(
            {"email_verified": True, "email": "other@example.test", "sub": "123"}
        ),
    )
    path = "/api/oauth/google/callback"
    assert (
        client.get(path, params={"state": begin(), "code": "code"}).status_code == 409
    )
    assert not client.get(base).json()["connected"]
    monkeypatch.setattr(
        co.httpx,
        "get",
        lambda *args, **kwargs: result(
            {"email_verified": True, "email": "operator@example.test", "sub": "123"}
        ),
    )
    assert (
        client.get(
            path, params={"state": begin(), "code": "code"}, follow_redirects=False
        ).status_code
        == 303
    )
    assert client.get(base).json()["connected"]
    with pool.connection() as c:
        assert (
            co.vault().decrypt(
                bytes(c.execute("SELECT tokens FROM connections").fetchone()["tokens"])
            )
            == b"{}"
        )
