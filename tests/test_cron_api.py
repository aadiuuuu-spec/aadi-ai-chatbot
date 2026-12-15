from fastapi.testclient import TestClient

from api import index


def test_cron_route_is_registered_and_rejects_invalid_secret(monkeypatch):
    monkeypatch.delenv("CRON_SECRET", raising=False)

    assert "/api/cron" in {route.path for route in index.app.routes}

    response = TestClient(index.app).get(
        "/api/cron",
        params={"force": "true"},
        headers={"Authorization": "Bearer wrong"},
    )

    assert response.status_code == 401
    assert response.json() == {"detail": "Unauthorized"}


def test_cron_passes_force_and_returns_delivery_metrics(monkeypatch):
    monkeypatch.setenv("CRON_SECRET", "test-secret")
    bot = object()
    lifecycle = {"initialized": 0, "shutdown": 0}

    class FakeApplication:
        def __init__(self):
            self.bot = bot

        async def initialize(self):
            lifecycle["initialized"] += 1

        async def shutdown(self):
            lifecycle["shutdown"] += 1

    async def send_games(received_bot, force=False):
        assert received_bot is bot
        assert force is True
        return {
            "registered_groups": 3,
            "delivered": 2,
            "skipped": 1,
            "failed": 0,
        }

    monkeypatch.setattr(index, "build_application", FakeApplication)
    monkeypatch.setattr(index, "send_auto_number_games", send_games)

    response = TestClient(index.app).get(
        "/api/cron",
        params={"force": "true"},
        headers={"Authorization": "Bearer test-secret"},
    )

    assert response.status_code == 200
    assert response.json() == {
        "ok": True,
        "registered_groups": 3,
        "delivered": 2,
        "skipped": 1,
        "failed": 0,
    }
    assert lifecycle == {"initialized": 1, "shutdown": 1}
