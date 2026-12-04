import asyncio
import pytest
import os
import json

import httpx
from fastapi import FastAPI
from social import subscription
from social.auth import admin


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX filesystem permissions or Unix sockets")
def test_subscription_owner_gate_and_private_bridge(tmp_path, monkeypatch):
    path = str(tmp_path / "draft.sock")
    monkeypatch.setattr(subscription, "SOCKET", path)
    monkeypatch.setenv("SOCIAL_CODEX_OWNER", "7")
    monkeypatch.setenv("SOCIAL_CODEX_WORKSPACE", "12")
    app = FastAPI()
    app.include_router(subscription.router)
    who = {"role": "admin", "user_id": 8, "workspace_id": 12}
    app.dependency_overrides[admin] = lambda: dict(who)
    received = []

    async def handler(r, w):
        data = json.loads(await r.readline())
        received.append(data)
        results = {
            "status": {"connected": False, "available": True},
            "login": {
                "verification_url": "https://auth.openai.com/codex/device",
                "user_code": "TEST",
            },
            "generate": {"text": "test draft"},
            "logout": {"connected": False},
        }
        w.write(json.dumps({"data": results[data["op"]]}).encode() + b"\n")
        await w.drain()
        w.close()

    async def run():
        server = await asyncio.start_unix_server(handler, path)
        async with (
            server,
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://test/api/llm/codex",
            ) as c,
        ):
            assert (await c.get("status")).json() == {
                "available": False,
                "connected": False,
            }
            assert (await c.post("login")).status_code == 403
            who["user_id"] = 7
            who["workspace_id"] = 13
            assert (await c.post("logout")).status_code == 403
            assert not received
            who["workspace_id"] = 12
            assert (await c.get("status")).json()["available"]
            assert (await c.post("login")).json()["user_code"] == "TEST"
            assert (await c.post("generate", json={"prompt": "ok"})).json()[
                "text"
            ] == "test draft"
            assert (
                await c.post("generate", json={"prompt": "x", "model": "invalid/model"})
            ).status_code == 422
            assert not (await c.post("logout")).json()["connected"]
            assert [x["op"] for x in received] == [
                "status",
                "login",
                "generate",
                "logout",
            ]

    asyncio.run(run())
