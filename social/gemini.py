"""Gemini Developer API catalog and text generation, scoped to the workspace key."""

import hashlib
import re
import threading
import time
from collections import OrderedDict

import httpx
from fastapi import HTTPException

BASE = "https://generativelanguage.googleapis.com/v1beta"
_lock = threading.Lock()
_cache = OrderedDict()
_name = re.compile(r"gemini-[a-z0-9.-]+")


def request(path, key, *, params=None, body=None):
    try:
        response = httpx.request(
            "POST" if body else "GET",
            BASE + path,
            params=params,
            headers={"x-goog-api-key": key},
            json=body,
            timeout=httpx.Timeout(50 if body else 8, connect=5),
        )
        if response.status_code == 429:
            raise HTTPException(429, "מכסת Gemini מוצתה זמנית")
        if response.status_code in (400, 401, 403) and not body:
            raise HTTPException(422, "בדקו שמפתח Gemini פעיל ומורשה ל־Gemini API")
        response.raise_for_status()
        data = response.json()
        if isinstance(data, dict):
            return data
    except (httpx.HTTPError, ValueError):
        pass
    raise HTTPException(502, "Gemini לא השלים את הבקשה")


def load_models(key):
    # Only public model metadata is returned. Google decides what this key can use.
    models = {}
    token = None
    for _ in range(10):
        params = {"pageSize": 100}
        if token:
            params["pageToken"] = token
        data = request("/models", key, params=params)
        records = data.get("models", [])
        if not isinstance(records, list):
            raise HTTPException(502, "קטלוג Gemini אינו תקין")
        for model in records:
            model_id = model.get("name", "").removeprefix("models/")
            if (
                _name.fullmatch(model_id)
                and "generateContent" in model.get("supportedGenerationMethods", [])
                and not any(
                    x in model_id
                    for x in (
                        "-image",
                        "-tts",
                        "-audio",
                        "-live",
                        "-robotics",
                        "-computer-use",
                    )
                )
            ):
                models[model_id] = {
                    "id": model_id,
                    "name": model.get("displayName") or model_id,
                }
        token = data.get("nextPageToken")
        if not token:
            break
    return sorted(models.values(), key=lambda m: m["name"].casefold())


def catalog(key):
    fingerprint = hashlib.sha256(key.encode()).digest()
    with _lock:
        cached = _cache.get(fingerprint)
        if cached and cached[0] > time.monotonic():
            _cache.move_to_end(fingerprint)
            return cached[1]
    models = load_models(key)
    with _lock:
        _cache[fingerprint] = (time.monotonic() + 3600, models)
        _cache.move_to_end(fingerprint)
        while len(_cache) > 32:
            _cache.popitem(last=False)
    return models


def draft(model, prompt, key):
    data = request(
        "/models/" + model + ":generateContent",
        key,
        body={
            "systemInstruction": {
                "parts": [
                    {
                        "text": "Produce draft text for a human editor in the requested language."
                    }
                ]
            },
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "maxOutputTokens": 4096,
                "responseMimeType": "text/plain",
            },
        },
    )
    try:
        parts = data["candidates"][0]["content"]["parts"]
        text = "".join(
            p["text"]
            for p in parts
            if isinstance(p.get("text"), str) and not p.get("thought")
        )
    except (IndexError, KeyError, TypeError):
        text = ""
    if not text.strip():
        raise HTTPException(502, "Gemini לא החזיר טקסט לטיוטה")
    return {"text": text[:30000]}
