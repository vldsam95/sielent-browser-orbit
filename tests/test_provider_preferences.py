import base64
from io import BytesIO

from PIL import Image
import pytest
from fastapi import HTTPException

from social import domain, gemini, llm


def test_avatar_and_preferences_are_atomic(env):
    who, persona, _, pool = env
    image = BytesIO()
    Image.new("RGB", (48, 48), "violet").save(image, "PNG")
    payload = base64.b64encode(image.getvalue()).decode()
    item = domain.edit_persona(
        persona,
        domain.PersonaEdit(
            name="New",
            revision=1,
            avatar=payload,
            llm_provider="gemini",
            llm_model="gemini-demo",
        ),
        who,
    )
    assert item["avatar_revision"] == 2
    assert domain.persona_avatar(persona, who).body[8:12] == b"WEBP"
    with pytest.raises(HTTPException, match="404"):
        domain.persona_avatar(persona, {**who, "workspace_id": -1})
    with pytest.raises(HTTPException, match="422"):
        domain.edit_persona(
            persona,
            domain.PersonaEdit(name="Invalid", revision=2, avatar="bm90IGltYWdl"),
            who,
        )
    with pytest.raises(HTTPException, match="409"):
        domain.edit_persona(
            persona, domain.PersonaEdit(name="Stale", revision=1, avatar=""), who
        )
    legacy = domain.edit_persona(
        persona, domain.PersonaEdit(name="Existing client", revision=2), who
    )
    assert (
        legacy["avatar_revision"] == 2
        and legacy["llm_provider"] == "gemini"
        and legacy["llm_model"] == "gemini-demo"
    )
    removed = domain.edit_persona(
        persona, domain.PersonaEdit(name="Cleared", revision=3, avatar=""), who
    )
    assert removed["avatar_revision"] is None
    with pytest.raises(HTTPException, match="404"):
        domain.persona_avatar(persona, who)


def test_gemini_models_key_encryption_and_generation(env, monkeypatch):
    who, _, _, pool = env
    monkeypatch.setattr(llm, "connect", pool.connection)
    calls = []

    def provider(path, key, *, params=None, body=None):
        calls.append((path, params, body))
        if path == "/models" and not params.get("pageToken"):
            return {
                "models": [
                    {
                        "name": "models/gemini-image",
                        "supportedGenerationMethods": ["generateContent"],
                    }
                ],
                "nextPageToken": "page-2",
            }
        if path == "/models":
            return {
                "models": [
                    {
                        "name": "models/gemini-99.5-flash",
                        "displayName": "Flash QA",
                        "supportedGenerationMethods": ["generateContent"],
                    }
                ]
            }
        assert key == "Gemini_QA_Key_100"
        return {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {"text": "hidden", "thought": True},
                            {"text": "Draft content"},
                        ]
                    }
                }
            ]
        }

    monkeypatch.setattr(gemini, "request", provider)
    assert not llm.gemini_status(who)["configured"]
    assert (
        llm.configure_gemini(llm.KeyInput(key="Gemini_QA_Key_100"), who)["model_count"]
        == 1
    )
    assert llm.models(who, "gemini")["models"] == [
        {"id": "gemini-99.5-flash", "name": "Flash QA"}
    ]
    with pool.connection() as c:
        assert b"Gemini_QA_Key_100" not in bytes(
            c.execute("SELECT secret FROM llm_keys").fetchone()["secret"]
        )
    assert not llm.gemini_status({**who, "workspace_id": -1})["configured"]
    data = llm.Generation(provider="gemini", model="gemini-99.5-flash", prompt="Write")
    assert llm.generate(data, who) == {"text": "Draft content"}
    assert len(calls) == 3
    with pytest.raises(HTTPException, match="422"):
        llm.generate(data.model_copy(update={"model": "old-model"}), who)
    llm.delete_gemini(who)
    assert not llm.gemini_status(who)["configured"]


def test_openrouter_workspace_key_falls_back_to_server(env, monkeypatch):
    who, _, _, pool = env
    monkeypatch.setattr(llm, "connect", pool.connection)
    monkeypatch.setenv("OPENROUTER_API_KEY", "server-key")
    assert llm.openrouter_status(who) == {"configured": True, "source": "server"}
    calls = []

    def fake(path, *, secret=None, body=None):
        calls.append((path, secret))
        return {"choices": [{"message": {"content": "QA draft"}}]}

    monkeypatch.setattr(llm, "provider", fake)
    monkeypatch.setattr(llm, "model_catalog", lambda: [{"id": "qa/model"}])
    key = "test-openrouter-secret"
    assert llm.configure_openrouter(llm.KeyInput(key=key), who) == {
        "configured": True,
        "source": "workspace",
    }
    with pool.connection() as c:
        assert key.encode() not in bytes(
            c.execute(
                "SELECT secret FROM llm_keys WHERE provider='openrouter'"
            ).fetchone()["secret"]
        )
    assert llm.generate(llm.Generation(model="qa/model", prompt="test"), who) == {
        "text": "QA draft"
    }
    assert calls == [("/key", key), ("/chat/completions", key)]
    assert llm.openrouter_status({**who, "workspace_id": -1})["source"] == "server"
    assert llm.delete_openrouter(who)["source"] == "server"
    assert llm.openrouter_key(who) == "server-key"
