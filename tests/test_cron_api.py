import asyncio

import pytest
from fastapi import HTTPException

from api import cron


def test_cron_rejects_missing_or_invalid_secret(monkeypatch):
    monkeypatch.delenv("CRON_SECRET", raising=False)
    monkeypatch.setattr(
        cron,
        "init",
        lambda: (_ for _ in ()).throw(AssertionError("database must not initialize")),
    )
    monkeypatch.setattr(
        cron,
        "Bot",
        lambda **_kwargs: (_ for _ in ()).throw(AssertionError("Telegram Bot must not initialize")),
    )

    with pytest.raises(HTTPException) as error:
        asyncio.run(cron.cron_number_games("Bearer wrong", force=True))

    assert error.value.status_code == 401


def test_cron_initializes_database_and_bot_then_delivers_games(monkeypatch):
    monkeypatch.setenv("CRON_SECRET", "test-secret")
    monkeypatch.setattr(cron, "TOKEN", "test-token")
    lifecycle = {"database": 0, "initialized": 0, "shutdown": 0}
    # asyncio.to_thread invokes the synchronous initializer in a worker thread.
    def init_database():
        lifecycle["database"] += 1

    class FakeBotClient:
        def __init__(self, token):
            assert token == "test-token"

        async def initialize(self):
            lifecycle["initialized"] += 1

        async def shutdown(self):
            lifecycle["shutdown"] += 1

    monkeypatch.setattr(cron, "init", init_database)
    monkeypatch.setattr(cron, "Bot", FakeBotClient)

    async def send_games(received_bot, force=False):
        assert isinstance(received_bot, FakeBotClient)
        assert force is True
        return {"registered_groups": 3, "delivered": 2, "skipped": 1, "failed": 0}

    monkeypatch.setattr(cron, "send_auto_number_games", send_games)

    result = asyncio.run(cron.cron_number_games("Bearer test-secret", force=True))

    assert result == {
        "ok": True,
        "registered_groups": 3,
        "delivered": 2,
        "skipped": 1,
        "failed": 0,
    }
    assert lifecycle == {"database": 1, "initialized": 1, "shutdown": 1}


def test_cron_shuts_down_bot_when_delivery_fails(monkeypatch):
    monkeypatch.setenv("CRON_SECRET", "test-secret")
    monkeypatch.setattr(cron, "TOKEN", "test-token")
    lifecycle = {"initialized": 0, "shutdown": 0}

    class FakeBotClient:
        async def initialize(self):
            lifecycle["initialized"] += 1

        async def shutdown(self):
            lifecycle["shutdown"] += 1

    monkeypatch.setattr(cron, "init", lambda: None)
    monkeypatch.setattr(cron, "Bot", lambda token: FakeBotClient())

    async def fail_delivery(_bot, force=False):
        raise RuntimeError("delivery failed")

    monkeypatch.setattr(cron, "send_auto_number_games", fail_delivery)

    with pytest.raises(RuntimeError, match="delivery failed"):
        asyncio.run(cron.cron_number_games("Bearer test-secret", force=True))

    assert lifecycle == {"initialized": 1, "shutdown": 1}


def test_cron_requires_bot_token_before_database_initialization(monkeypatch):
    monkeypatch.setenv("CRON_SECRET", "test-secret")
    monkeypatch.setattr(cron, "TOKEN", "")
    monkeypatch.setattr(
        cron,
        "init",
        lambda: (_ for _ in ()).throw(AssertionError("database must not initialize")),
    )

    with pytest.raises(HTTPException) as error:
        asyncio.run(cron.cron_number_games("Bearer test-secret", force=True))

    assert error.value.status_code == 500
    assert error.value.detail == "BOT_TOKEN is not configured"


def test_cron_shuts_down_bot_when_initialization_fails(monkeypatch):
    monkeypatch.setenv("CRON_SECRET", "test-secret")
    monkeypatch.setattr(cron, "TOKEN", "test-token")
    lifecycle = {"shutdown": 0}

    class FakeBotClient:
        async def initialize(self):
            raise RuntimeError("initialization failed")

        async def shutdown(self):
            lifecycle["shutdown"] += 1

    monkeypatch.setattr(cron, "init", lambda: None)
    monkeypatch.setattr(cron, "Bot", lambda token: FakeBotClient())

    with pytest.raises(RuntimeError, match="initialization failed"):
        asyncio.run(cron.cron_number_games("Bearer test-secret", force=True))

    assert lifecycle["shutdown"] == 1
