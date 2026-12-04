"""Only the configured installation owner may use their subscription in this workspace."""

import asyncio
import json
import os
from urllib.parse import urlsplit
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from social.auth import admin

router = APIRouter(prefix="/api/llm/codex")
SOCKET = "/run/codex-bridge/draft.sock"


class DraftPrompt(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    prompt: str = Field(min_length=1, max_length=12000)
    model: str | None = Field(
        default=None, min_length=1, max_length=100, pattern=r"^[a-zA-Z0-9_.-]+$"
    )


class LoginMode(BaseModel):
    mode: Literal["device", "tunnel"] = "device"


class CallbackInput(BaseModel):
    url: str = Field(min_length=1, max_length=10000)


def owner(who):
    return str(who["user_id"]) == os.getenv("SOCIAL_CODEX_OWNER") and str(
        who["workspace_id"]
    ) == os.getenv("SOCIAL_CODEX_WORKSPACE")


async def bridge(who, op, **args):
    if not owner(who):
        raise HTTPException(403, "המינוי זמין לבעל ההתקנה בלבד")
    try:
        async with asyncio.timeout(
            105 if op == "generate" else 55 if op == "callback" else 30
        ):
            reader, writer = await asyncio.open_unix_connection(
                SOCKET, limit=256 * 1024
            )
            try:
                writer.write(
                    json.dumps({"op": op, **args}, ensure_ascii=False).encode() + b"\n"
                )
                await writer.drain()
                result = json.loads(await reader.readline())
            finally:
                writer.close()
                await writer.wait_closed()
    except (OSError, TimeoutError, ValueError):
        raise HTTPException(503, "שירות המנוי אינו זמין כעת") from None
    if "error" in result:
        raise HTTPException(result["status"], result["error"])
    return result["data"]


@router.get("/status")
async def status(who=Depends(admin)):
    if not owner(who):
        return {"available": False, "connected": False}
    try:
        return await bridge(who, "status")
    except HTTPException as e:
        if e.status_code != 503:
            raise
        return {"available": False, "connected": False}


@router.post("/login")
async def login(data: LoginMode = LoginMode(), who=Depends(admin)):
    res = await bridge(who, "login", mode=data.mode)
    target = urlsplit(res["verification_url"])
    if (
        target.scheme != "https"
        or target.hostname not in {"auth.openai.com", "chatgpt.com"}
        or target.username
        or target.password
    ):
        raise HTTPException(502, "כתובת אימות שגויה")
    return res


@router.post("/callback")
async def callback(data: CallbackInput, who=Depends(admin)):
    return await bridge(who, "callback", url=data.url)


@router.post("/cancel")
async def cancel(who=Depends(admin)):
    return await bridge(who, "cancel")


@router.get("/models")
async def models(who=Depends(admin)):
    return await bridge(who, "models")


@router.post("/logout")
async def logout(who=Depends(admin)):
    return await bridge(who, "logout")


@router.post("/generate")
async def generate(data: DraftPrompt, who=Depends(admin)):
    return await bridge(who, "generate", prompt=data.prompt, model=data.model)
