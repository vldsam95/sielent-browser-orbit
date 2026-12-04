"""Optional, explicitly invoked draft generation. Credentials remain server-side."""

import os
import threading
import time
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from social.auth import admin, editor
from social import gemini
from social.connectors import vault
from social.db import connect

router = APIRouter(prefix="/api/llm")
BASE = "https://openrouter.ai/api/v1"
_catalog_lock = threading.Lock()
_catalog = []
_expires = 0.0
_generation_slots = threading.BoundedSemaphore(2)


class KeyInput(BaseModel):
    key: str = Field(min_length=12, max_length=256, pattern=r"^[a-zA-Z0-9_-]+$")


class Generation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    model: str = Field(min_length=1, max_length=200)
    provider: Literal["openrouter", "gemini"] = "openrouter"
    prompt: str = Field(min_length=1, max_length=12000)


def provider(path, *, body=None, secret=None):
    headers = {"Authorization": "Bearer " + secret} if secret else {}
    try:
        response = httpx.request(
            "POST" if body else "GET",
            BASE + path,
            headers=headers,
            json=body,
            timeout=httpx.Timeout(50 if body else 8, connect=5),
        )
        if response.status_code == 429:
            raise HTTPException(429, "OpenRouter is rate limiting requests")
        if response.status_code in (401, 402, 403):
            raise HTTPException(
                503, "Check the OpenRouter key, permissions and balance"
            )
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict) or "error" in data:
            raise ValueError()
        return data
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, "OpenRouter is currently unavailable") from None


def model_catalog():
    global _catalog, _expires
    with _catalog_lock:
        if time.monotonic() >= _expires:
            records = provider("/models").get("data")
            if not isinstance(records, list):
                raise HTTPException(502, "Invalid OpenRouter catalog")
            models = []
            for item in records:
                if not isinstance(item, dict) or not isinstance(item.get("id"), str):
                    continue
                arch = item.get("architecture") or {}
                if "text" not in arch.get(
                    "output_modalities", []
                ) or "text" not in arch.get("input_modalities", []):
                    continue
                models.append(
                    {"id": item["id"], "name": item.get("name") or item["id"]}
                )
            if not models:
                raise HTTPException(502, "Empty OpenRouter text model catalog")
            _catalog = sorted(models, key=lambda x: x["name"].casefold())
            _expires = time.monotonic() + 3600
        return _catalog


def saved_key(who, name):
    with connect() as c:
        row = c.execute(
            "SELECT secret FROM llm_keys WHERE workspace_id=%s AND provider=%s",
            (who["workspace_id"], name),
        ).fetchone()
    return vault().decrypt(bytes(row["secret"])).decode() if row else None


def openrouter_key(who):
    return saved_key(who, "openrouter") or os.environ.get("OPENROUTER_API_KEY")


@router.get("/openrouter")
def openrouter_status(who=Depends(admin)):
    source = (
        "workspace"
        if saved_key(who, "openrouter")
        else "server"
        if os.environ.get("OPENROUTER_API_KEY")
        else None
    )
    return {"configured": bool(source), "source": source}


@router.put("/openrouter")
def configure_openrouter(data: KeyInput, who=Depends(admin)):
    # Validate the credential without generating content or spending credits.
    provider("/key", secret=data.key)
    with connect() as c:
        c.execute(
            """INSERT INTO llm_keys VALUES(%s,'openrouter',%s)
            ON CONFLICT(workspace_id,provider) DO UPDATE SET secret=EXCLUDED.secret""",
            (who["workspace_id"], vault().encrypt(data.key.encode())),
        )
    return {"configured": True, "source": "workspace"}


@router.delete("/openrouter")
def delete_openrouter(who=Depends(admin)):
    with connect() as c:
        c.execute(
            "DELETE FROM llm_keys WHERE workspace_id=%s AND provider='openrouter'",
            (who["workspace_id"],),
        )
    return openrouter_status(who)


@router.get("/gemini")
def gemini_status(who=Depends(admin)):
    return {"configured": bool(saved_key(who, "gemini"))}


@router.put("/gemini")
def configure_gemini(data: KeyInput, who=Depends(admin)):
    models = gemini.catalog(data.key)
    if not models:
        raise HTTPException(422, "לא נמצאו מודלי טקסט למפתח הזה")
    with connect() as c:
        c.execute(
            """INSERT INTO llm_keys VALUES(%s,'gemini',%s) ON CONFLICT(workspace_id,provider)
                     DO UPDATE SET secret=EXCLUDED.secret""",
            (who["workspace_id"], vault().encrypt(data.key.encode())),
        )
    return {"configured": True, "model_count": len(models)}


@router.delete("/gemini")
def delete_gemini(who=Depends(admin)):
    with connect() as c:
        c.execute(
            "DELETE FROM llm_keys WHERE workspace_id=%s AND provider='gemini'",
            (who["workspace_id"],),
        )
    return {"configured": False}


@router.get("/models")
def models(
    who=Depends(editor), provider: Literal["openrouter", "gemini"] = "openrouter"
):
    if provider == "gemini":
        key = saved_key(who, "gemini")
        return {"configured": bool(key), "models": gemini.catalog(key) if key else []}
    configured = bool(openrouter_key(who))
    return {"configured": configured, "models": model_catalog() if configured else []}


@router.post("/generate")
def generate(data: Generation, who=Depends(editor)):
    if not _generation_slots.acquire(blocking=False):
        raise HTTPException(429, "Draft generation is busy, try again later")
    try:
        if data.provider == "gemini":
            secret = saved_key(who, "gemini")
            if not secret:
                raise HTTPException(503, "יש להגדיר מפתח Gemini בהגדרות")
            if data.model not in {m["id"] for m in gemini.catalog(secret)}:
                raise HTTPException(422, "בחרו מודל מקטלוג Gemini הנוכחי")
            return gemini.draft(data.model, data.prompt, secret)
        secret = openrouter_key(who)
        if not secret:
            raise HTTPException(503, "OpenRouter is not configured")
        if data.model not in {m["id"] for m in model_catalog()}:
            raise HTTPException(422, "Select a text model from the current catalog")
        result = provider(
            "/chat/completions",
            secret=secret,
            body={
                "model": data.model,
                "max_tokens": 1200,
                "messages": [
                    {
                        "role": "system",
                        "content": "Produce a draft for a human editor in the requested language. Return the draft text only.",
                    },
                    {"role": "user", "content": data.prompt},
                ],
            },
        )
        try:
            text = result["choices"][0]["message"]["content"]
        except (IndexError, TypeError, KeyError):
            text = None
        if not isinstance(text, str) or not text.strip():
            raise HTTPException(502, "OpenRouter returned no draft text")
        return {"text": text}
    finally:
        _generation_slots.release()
