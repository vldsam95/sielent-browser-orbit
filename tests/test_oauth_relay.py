import asyncio
import importlib.util
from pathlib import Path

import pytest


def test_relay_accepts_one_callback_and_keeps_exchange_on_loopback(monkeypatch):
    path = Path(__file__).resolve().parents[1] / "deploy/codex/callback.py"
    spec = importlib.util.spec_from_file_location("relay", path)
    relay = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(relay)
    callback = relay.Callback(
        "https://auth.openai.com/oauth/authorize?redirect_uri=http%3A%2F%2F127.0.0.1%3A1455%2Fauth%2Fcallback&state=STATE&code_challenge_method=S256&code_challenge=challenge"
    )
    relayed = []

    async def request(path):
        relayed.append(path)
        return (
            (302, "http://127.0.0.1:1455/success?discard=provider")
            if path.startswith("/auth/")
            else (200, "")
        )

    monkeypatch.setattr(callback, "request", request)

    async def run():
        for bad in (
            "https://evil.test/auth/callback?state=STATE&code=mock",
            "http://localhost:1455/success?state=STATE&code=mock",
            "http://localhost:1455/auth/callback?state=not-orbit&code=mock",
        ):
            with pytest.raises(relay.InvalidCallback):
                await callback.redeem(bad)
        url = "http://localhost:1455/auth/callback?state=STATE&code=mock"
        await callback.redeem(url)
        with pytest.raises(relay.InvalidCallback):
            await callback.redeem(url)

    asyncio.run(run())
    assert relayed == ["/auth/callback?state=STATE&code=mock", "/success"]
