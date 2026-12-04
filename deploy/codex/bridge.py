"""Private single-owner draft service. The HTTP app has access only to this socket."""

import asyncio
import contextlib
import json
import os
import re
import signal
import time
from pathlib import Path
from functools import partial

from callback import Callback, InvalidCallback, tunnel

SOCKET = "/run/bridge/draft.sock"
COMMAND = ["codex", "app-server", "--stdio", "--strict-config"]
SETTINGS = {
    "approval_policy": "never",
    "sandbox_mode": "read-only",
    "web_search": "disabled",
    "features.view_image": False,
    "features.goals": False,
    "features.image_generation": False,
    "features.default_mode_request_user_input": False,
    "tools.experimental_request_user_input.enabled": False,
    "features.shell_tool": False,
    "features.unified_exec": False,
    "features.code_mode": False,
    "features.code_mode_only": False,
    "features.code_mode_host": False,
    "features.multi_agent": False,
    "features.multi_agent_v2": False,
    "features.apps": False,
    "features.enable_mcp_apps": False,
    "features.hooks": False,
    "features.memories": False,
    "features.in_app_browser": False,
    "features.tool_suggest": False,
    "features.skill_search": False,
    "features.request_permissions_tool": False,
    "features.responses_websockets_v2": False,
    "cli_auth_credentials_store": "file",
    "history.persistence": "none",
    "analytics.enabled": False,
    "feedback.enabled": False,
}


class Rejected(Exception):
    def __init__(self, message, status=503):
        super().__init__(message)
        self.status = status


class RPC:
    def __init__(self, process):
        self.p = process
        self.sequence = 0

    async def send(self, value):
        self.p.stdin.write(json.dumps(value, ensure_ascii=False).encode() + b"\n")
        await self.p.stdin.drain()

    async def receive(self):
        while True:
            raw = await self.p.stdout.readline()
            if not raw:
                raise Rejected("Codex stopped")
            msg = json.loads(raw)
            if "method" in msg and "id" in msg:
                await self.send(
                    {
                        "id": msg["id"],
                        "error": {
                            "code": -32601,
                            "message": "Unavailable in drafting mode",
                        },
                    }
                )
                continue
            return msg

    async def call(self, method, params):
        self.sequence += 1
        await self.send({"id": self.sequence, "method": method, "params": params})
        while True:
            msg = await self.receive()
            if msg.get("id") == self.sequence:
                if "error" in msg:
                    raise Rejected("Codex could not complete that operation")
                return msg["result"]


@contextlib.asynccontextmanager
async def session(extra_settings=None):
    args = list(COMMAND)
    for key, value in (SETTINGS | (extra_settings or {})).items():
        args.extend(["-c", key + "=" + json.dumps(value)])
    proc = await asyncio.create_subprocess_exec(
        *args,
        stdin=-1,
        stdout=-1,
        stderr=asyncio.subprocess.DEVNULL,
        start_new_session=True,
        limit=4 * 1024 * 1024,
    )
    try:
        rpc = RPC(proc)
        await rpc.call(
            "initialize",
            {
                "clientInfo": {
                    "name": "social_drafts",
                    "title": "Social drafts",
                    "version": "1",
                },
                "capabilities": {"experimentalApi": True},
            },
        )
        await rpc.send({"method": "initialized"})
        yield rpc
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
        await proc.wait()


async def chatgpt_account(rpc):
    account = (await rpc.call("account/read", {"refreshToken": False})).get("account")
    if isinstance(account, dict) and account.get("type") == "chatgpt":
        return {
            key: account[key][:254]
            for key in ("email", "planType")
            if isinstance(account.get(key), str)
        }
    return None


async def connected(rpc):
    return await chatgpt_account(rpc) is not None


async def draft(rpc, prompt, model=None):
    thread = await rpc.call(
        "thread/start",
        {
            **({"model": model} if model else {}),
            "ephemeral": True,
            "environments": [],
            "dynamicTools": [],
            "sandbox": "read-only",
            "approvalPolicy": "never",
            "baseInstructions": "Write one draft in the requested language. Return the draft text only. You have no tools or environment.",
        },
    )
    if thread["thread"].get("environments") != []:
        raise Rejected("Isolated environment was not confirmed")
    thread_id = thread["thread"]["id"]
    started = await rpc.call(
        "turn/start",
        {
            "threadId": thread_id,
            "environments": [],
            "input": [{"type": "text", "text": prompt}],
            "approvalPolicy": "never",
        },
    )
    turn_id = started["turn"]["id"]
    text = ""
    while True:
        msg = await rpc.receive()
        params = msg.get("params", {})
        if params.get("threadId") != thread_id:
            continue
        if msg.get("method") == "item/completed" and params.get("turnId") == turn_id:
            item = params["item"]
            if item["type"] == "agentMessage" and item.get("phase") != "commentary":
                text = item.get("text", "")
        if msg.get("method") == "turn/completed" and params["turn"]["id"] == turn_id:
            if params["turn"]["status"] != "completed" or not text.strip():
                raise Rejected("Codex did not return a draft")
            return {"text": text[:40000]}


class Bridge:
    def __init__(self):
        self.login_task = None
        self.login_lock = asyncio.Lock()
        self.draft_lock = asyncio.Lock()
        self.status_lock = asyncio.Lock()
        self.last_account = None
        self.status_until = 0.0
        self.catalog_until = 0.0
        self.catalog = []
        self.callback = None

    async def models(self):
        if time.monotonic() < self.catalog_until:
            return self.catalog
        # Read the authenticated Codex catalog, then constrain generation to the
        # models bundled with this tested build and its tool restrictions.
        supported = {
            m["slug"]
            for m in json.loads(Path("/opt/draft-models.json").read_text())["models"]
            if m.get("visibility") == "list"
        }
        async with session() as rpc:
            if not await connected(rpc):
                raise Rejected("Sign in to your ChatGPT subscription first", 409)
            choices = []
            cursor = None
            for _ in range(10):
                page = await rpc.call(
                    "model/list",
                    {
                        "limit": 50,
                        "includeHidden": False,
                        **({"cursor": cursor} if cursor else {}),
                    },
                )
                for row in page["data"]:
                    model = row.get("model", row.get("id"))
                    if (
                        model in supported
                        and not row.get("hidden")
                        and "text" in row.get("inputModalities", ["text"])
                    ):
                        choices.append(
                            {
                                "id": model,
                                "name": row.get("displayName") or model,
                                "default": row.get("isDefault", False),
                            }
                        )
                cursor = page.get("nextCursor")
                if not cursor:
                    break
        self.catalog = choices
        self.catalog_until = time.monotonic() + 300
        return choices

    async def redeem(self, url):
        if not self.callback:
            raise InvalidCallback("No browser sign-in is in progress")
        await self.callback.redeem(url)

    async def pending_login(self, issued, mode):
        try:
            async with asyncio.timeout(900), session() as rpc:
                res = await rpc.call(
                    "account/login/start",
                    {"type": "chatgpt" if mode == "tunnel" else "chatgptDeviceCode"},
                )
                if mode == "tunnel":
                    self.callback = Callback(res["authUrl"])
                    result = {"verification_url": res["authUrl"], "mode": "tunnel"}
                else:
                    result = {
                        "verification_url": res["verificationUrl"],
                        "user_code": res["userCode"],
                        "mode": "device",
                    }
                if not issued.done():
                    issued.set_result(result)
                while True:
                    msg = await rpc.receive()
                    if (
                        msg.get("method") == "account/login/completed"
                        and msg.get("params", {}).get("loginId") == res["loginId"]
                    ):
                        self.status_until = self.catalog_until = 0.0
                        return
        except (Exception, asyncio.CancelledError):
            if not issued.done():
                issued.set_exception(Rejected("ChatGPT login unavailable"))
        finally:
            self.callback = None

    async def handle(self, data):
        op = data.get("op")
        if op == "login":
            async with self.login_lock:
                if self.login_task and not self.login_task.done():
                    raise Rejected(
                        "A sign-in is already pending. Cancel it to restart.", 409
                    )
                future = asyncio.get_running_loop().create_future()
                self.login_task = asyncio.create_task(
                    self.pending_login(future, data.get("mode", "device"))
                )
                try:
                    return await asyncio.wait_for(future, 18)
                except BaseException:
                    self.login_task.cancel()
                    raise
        if op == "callback":
            try:
                await self.redeem(data["url"])
                return {"received": True}
            except (InvalidCallback, ValueError):
                raise Rejected(
                    "OAuth callback is invalid, expired, or belongs to another sign-in",
                    400,
                ) from None
        if op in ("logout", "cancel"):
            async with self.login_lock:
                if self.draft_lock.locked():
                    raise Rejected("A draft is being generated", 409)
                if self.login_task and not self.login_task.done():
                    self.login_task.cancel()
                    await self.login_task
                if op == "cancel":
                    return {"cancelled": True}
                async with session() as rpc:
                    await rpc.call("account/logout", {})
                    self.status_until = self.catalog_until = 0.0
                    self.last_account = None
                    return {"connected": False}
        if op == "status":
            async with self.status_lock:
                pending = self.login_task and not self.login_task.done()
                if (
                    time.monotonic() > self.status_until
                    and not pending
                    and not self.draft_lock.locked()
                ):
                    async with session() as rpc:
                        self.last_account = await chatgpt_account(rpc)
                        self.status_until = time.monotonic() + 5
                return {
                    "available": True,
                    "connected": self.last_account is not None,
                    "account": self.last_account,
                    "pending": bool(pending),
                }
        if op == "models":
            async with self.status_lock:
                return {"models": await self.models()}
        if op == "generate":
            prompt = data.get("prompt")
            if not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= 12000:
                raise Rejected("Invalid draft prompt", 422)
            if self.draft_lock.locked() or self.login_lock.locked():
                raise Rejected("Draft service is busy", 429)
            async with self.draft_lock:
                async with self.status_lock:
                    models = await self.models()
                model = data.get("model") or next(
                    (m["id"] for m in models if m["default"]),
                    models[0]["id"] if models else "",
                )
                if model not in {m["id"] for m in models} or not re.fullmatch(
                    r"[a-zA-Z0-9_.-]{1,100}", model
                ):
                    raise Rejected(
                        "Choose a model from the current ChatGPT catalog", 422
                    )
                async with session(
                    {"model_catalog_json": "/opt/draft-models.json"}
                ) as rpc:
                    if not await connected(rpc):
                        raise Rejected(
                            "Sign in to your ChatGPT subscription first", 409
                        )
                    return await draft(rpc, prompt, model)
        raise Rejected("Unknown operation", 404)

    async def connection(self, reader, writer):
        try:
            data = json.loads(await asyncio.wait_for(reader.readline(), 4))
            async with asyncio.timeout(
                100
                if data.get("op") == "generate"
                else 50
                if data.get("op") == "callback"
                else 25
            ):
                reply = {"data": await self.handle(data)}
        except Rejected as e:
            reply = {"error": str(e), "status": e.status}
        except Exception:
            reply = {"error": "Subscription service unavailable", "status": 503}
        try:
            writer.write(json.dumps(reply, ensure_ascii=False).encode() + b"\n")
            await writer.drain()
        finally:
            writer.close()


async def main():
    os.umask(0o077)
    path = Path(SOCKET)
    if path.is_socket():
        path.unlink()
    bridge = Bridge()
    server = await asyncio.start_unix_server(bridge.connection, SOCKET, limit=96 * 1024)
    relay = await asyncio.start_server(
        partial(tunnel, bridge), "0.0.0.0", 31455, limit=16384
    )
    async with server, relay:
        await asyncio.gather(server.serve_forever(), relay.serve_forever())


if __name__ == "__main__":
    asyncio.run(main())
