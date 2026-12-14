import asyncio

import pytest
from fastapi import HTTPException

from api import cron


def test_cron_rejects_missing_or_invalid_secret(monkeypatch):
    monkeypatch.delenv("CRON_SECRET", raising=False)
    monkeypatch.setattr(
        cron,
        "build_application",
        lambda: (_ for _ in ()).throw(AssertionError("application must not initialize")),
    )

    with pytest.raises(HTTPException) as error:
        asyncio.run(cron.cron_number_games("Bearer wrong", force=True))

    assert error.value.status_code == 401


def test_cron_passes_force_and_returns_delivery_metrics(monkeypatch):
    monkeypatch.setenv("CRON_SECRET", "test-secret")
    bot = object()
    lifecycle = {"initialized": 0, "shutdown": 0}
    class FakeApplication:
        def __init__(self):
            self.bot = bot

        async def initialize(self):
            _increment(lifecycle, "initialized")

        async def shutdown(self):
            _increment(lifecycle, "shutdown")

    app = FakeApplication()

    async def send_games(received_bot, force=False):
        assert received_bot is bot
        assert force is True
        return {"registered_groups": 3, "delivered": 2, "skipped": 1, "failed": 0}

    monkeypatch.setattr(cron, "build_application", lambda: app)
    monkeypatch.setattr(cron, "send_auto_number_games", send_games)

    result = asyncio.run(cron.cron_number_games("Bearer test-secret", force=True))

    assert result == {
        "ok": True,
        "registered_groups": 3,
        "delivered": 2,
        "skipped": 1,
        "failed": 0,
    }
    assert lifecycle == {"initialized": 1, "shutdown": 1}


def _increment(state, key):
    state[key] += 1
