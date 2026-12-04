import asyncio
import os
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import httpx
import psycopg
import pytest
from fastapi import FastAPI, HTTPException
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from psycopg import sql
from psycopg.rows import dict_row

from social import agents, domain, llm
from social.auth import admin

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def records(monkeypatch):
    dsn = os.environ.get("SOCIAL_TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("Set SOCIAL_TEST_DATABASE_URL to an isolated test database")
    schema = "mcpqa_" + uuid4().hex
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))

    @contextmanager
    def connect():
        with psycopg.connect(dsn, options=f"-c search_path={schema}", row_factory=dict_row) as db:
            yield db

    try:
        with connect() as db:
            for name in ("auth", "domain", "agents"):
                db.execute((ROOT / "social" / f"{name}.sql").read_text())
            db.execute("INSERT INTO workspaces(name) VALUES('qa'),('private')")
            db.execute("INSERT INTO users(workspace_id,username,role,password_hash) VALUES(1,'editor','admin','unused')")
            db.execute("INSERT INTO personas(workspace_id,name,kind) VALUES(1,'Brand','brand'),(1,'Unrelated','ai'),(2,'Other','creator')")
            db.execute("INSERT INTO profiles(workspace_id,persona_id,platform,handle) VALUES(1,1,'medium','QA'),(1,2,'medium','other')")
        monkeypatch.setattr(agents, "connect", connect)
        monkeypatch.setattr(domain, "connect", connect)
        yield connect
    finally:
        with psycopg.connect(dsn, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


def test_agent_journey(records, monkeypatch):
    monkeypatch.setenv("PUBLIC_ORIGIN", "https://qa.invalid")
    manager = agents.StreamableHTTPSessionManager(agents.server, stateless=True, json_response=True)
    monkeypatch.setattr(agents, "mcp_session_manager", manager)
    app = FastAPI()
    app.include_router(agents.router)
    app.dependency_overrides[admin] = lambda: {"user_id": 1, "workspace_id": 1, "role": "admin"}
    agents.mount_mcp(app)

    async def run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="https://qa.invalid") as ui:
            path = "/api/agent-keys"
            async def issue(role, persona=1):
                return await ui.post(path, json={"name": role, "persona_id": persona, "role": role})
            assert (await issue("content", 3)).status_code == 404
            content = (await issue("content")).json()
            monitor = (await issue("monitor")).json()
            assert (await ui.get(path)).json()[0].keys().isdisjoint({"digest", "key"})
            assert (await ui.post("/mcp")).status_code == 401
            assert (await ui.post("/mcp", headers={"authorization": "Bearer " + content["key"],
                                                  "origin": "https://other.invalid"})).status_code == 403
            async with agents.mcp_session_manager.run():
                async def interact(key, role):
                    async with httpx.AsyncClient(transport=transport, headers={"Authorization": "Bearer " + key}) as client:
                        async with streamable_http_client("https://qa.invalid/mcp", http_client=client) as (reader, writer, _):
                            async with ClientSession(reader, writer) as session:
                                info = await session.initialize()
                                assert info.serverInfo.name == "social-agent-os"
                                names = {tool.name for tool in (await session.list_tools()).tools}
                                assert ("propose_draft" in names) == (role == "content")
                                context = await session.call_tool("context")
                                assert context.structuredContent["result"]["role"] == role
                                profiles = await session.call_tool("profiles", {})
                                assert [r["id"] for r in profiles.structuredContent["result"]] == [1]
                                proposal = {"profile_id": 1, "title": "Title", "body": "Body", "request_key": "request-01"}
                                if role == "content":
                                    assert (await session.call_tool("propose_draft", {**proposal, "profile_id": 2})).isError
                                    res = await session.call_tool("propose_draft", proposal)
                                    retry = await session.call_tool("propose_draft", proposal)
                                    assert res.structuredContent["result"]["id"] == retry.structuredContent["result"]["id"]
                                    assert (await session.call_tool("propose_draft", {**proposal, "body": "changed"})).isError
                                    wiki = {"slug":"brand","revision":0,"title":"Intro","body":"Brand fact","source":"User brief"}
                                    assert (await session.call_tool("update_wiki", wiki)).structuredContent["result"]["revision"] == 1
                                    assert (await session.call_tool("update_wiki", {**wiki,"body":"overwritten"})).isError
                                else:
                                    assert (await session.call_tool("propose_draft", proposal)).isError
                                    obs = {"source_url":"https://example.org/item/123","title":"Inbound","evidence":"Customer asked a question","kind":"reply"}
                                    a = await session.call_tool("report_observation", obs)
                                    b = await session.call_tool("report_observation", obs)
                                    assert a.structuredContent == b.structuredContent
                                    assert (await session.call_tool("claim_task", a.structuredContent["result"])).isError

                await asyncio.gather(interact(content["key"], "content"), interact(monitor["key"], "monitor"))
            assert (await ui.post(f"{path}/{content['id']}/revoke")).status_code == 200
            assert (await ui.post("/mcp", headers={"authorization": "Bearer " + content["key"]})).status_code == 401
        with records() as db:
            assert db.execute("select count(*) as n from tasks").fetchone()["n"] == 1
            assert db.execute("select count(*) as n from drafts").fetchone()["n"] == 1

    asyncio.run(run())


def test_llm_fallback_cache_and_limits(monkeypatch):
    monkeypatch.setattr(llm, "saved_key", lambda who, provider: None)
    monkeypatch.setenv("OPENROUTER_API_KEY", "qa-placeholder")
    monkeypatch.setattr(llm, "_expires", 0)
    monkeypatch.setattr(llm, "_catalog", [])
    calls = []
    def provider(path, **kwargs):
        calls.append(path)
        if path == "/models":
            return {"data": [{"id": "text-model", "architecture": {"output_modalities": ["text"], "input_modalities":["text"]}},
                             {"id":"audio-model","architecture":{"output_modalities":["audio"]}}]}
        assert set(kwargs["body"]) == {"model","messages","max_tokens"}
        return {"choices":[{"message":{"content":"Draft text"}}]}
    monkeypatch.setattr(llm, "provider", provider)
    assert len(llm.models({})["models"]) == 1
    assert llm.generate(llm.Generation(model="text-model",prompt="Brief"),{})["text"] == "Draft text"
    with pytest.raises(HTTPException) as e:
        llm.generate(llm.Generation(model="unknown",prompt="Brief"),{})
    assert e.value.status_code == 422
    assert calls.count("/models") == 1
    monkeypatch.delenv("OPENROUTER_API_KEY")
    assert llm.models({}) == {"configured":False,"models":[]}
