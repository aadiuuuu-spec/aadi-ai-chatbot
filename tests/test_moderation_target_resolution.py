import asyncio
from types import SimpleNamespace

import bot


class FakeCursor:
    def __init__(self, row, username="im_bakabot"):
        self.row = row
        self.username = username

    def fetchone(self):
        return self.row


class FakeConnection:
    def __init__(self, row, username="im_bakabot"):
        self.row = row
        self.username = username

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql, params):
        assert "FROM group_usernames WHERE username=?" in sql
        assert "ORDER BY CASE WHEN chat_id=? THEN 0 ELSE 1 END" in sql
        assert params == (self.username, -100123)
        return FakeCursor(self.row)


def make_update(args=None):
    message = SimpleNamespace(entities=[], reply_to_message=None, text="/promote @im_bakabot", parse_entity=lambda entity: "")
    return SimpleNamespace(
        effective_message=message,
        effective_chat=SimpleNamespace(id=-100123, type="supergroup"),
    )


def test_username_lookup_uses_cross_group_cache_and_verifies_current_membership(monkeypatch):
    monkeypatch.setattr(bot, "conn", lambda: FakeConnection({"user_id": 987654}))
    expected_user = SimpleNamespace(id=987654, username="im_bakabot")

    class FakeBot:
        async def get_chat_member(self, chat_id, user_id):
            assert chat_id == -100123
            assert user_id == 987654
            return SimpleNamespace(status="member", user=expected_user)

    target, error = asyncio.run(bot.resolve_moderation_target(
        make_update(), SimpleNamespace(bot=FakeBot()), ["@im_bakabot"]
    ))

    assert target is expected_user
    assert error is None


def test_unknown_username_explains_telegram_bot_api_limit(monkeypatch):
    monkeypatch.setattr(bot, "conn", lambda: FakeConnection(None))

    class FakeBot:
        async def get_chat_member(self, *args):
            raise AssertionError("Telegram must not be called for an unknown username")

    target, error = asyncio.run(bot.resolve_moderation_target(
        make_update(), SimpleNamespace(bot=FakeBot()), ["@im_bakabot"]
    ))

    assert target is None
    assert "does not let bots look up arbitrary personal usernames" in error
    assert "send a message in this group" in error


def test_username_resolution_rejects_private_chat(monkeypatch):
    monkeypatch.setattr(bot, "conn", lambda: FakeConnection({"user_id": 987654}))
    update = make_update()
    update.effective_chat.type = "private"

    class FakeBot:
        async def get_chat_member(self, *args):
            raise AssertionError("Private-chat username lookup must not call Telegram")

    target, error = asyncio.run(bot.resolve_moderation_target(
        update, SimpleNamespace(bot=FakeBot()), ["@im_bakabot"]
    ))

    assert target is None
    assert "only in groups" in error


def test_username_lookup_can_resolve_current_group_bot_admin_without_cache(monkeypatch):
    monkeypatch.setattr(bot, "conn", lambda: FakeConnection(None, "samxchatbot"))
    expected_user = SimpleNamespace(id=777001, username="samxchatbot", is_bot=True)

    class FakeBot:
        async def get_chat_administrators(self, chat_id, *, api_kwargs=None):
            assert chat_id == -100123
            assert api_kwargs == {"return_bots": True}
            return [
                SimpleNamespace(user=SimpleNamespace(id=111, username="other_admin")),
                SimpleNamespace(user=expected_user),
            ]

    target, error = asyncio.run(bot.resolve_moderation_target(
        make_update(), SimpleNamespace(bot=FakeBot()), ["@samxchatbot"]
    ))

    assert target is expected_user
    assert error is None


def test_username_lookup_can_resolve_other_bot_admin_without_cache(monkeypatch):
    monkeypatch.setattr(bot, "conn", lambda: FakeConnection(None))
    expected_user = SimpleNamespace(id=777002, username="im_bakabot", is_bot=True)

    class FakeBot:
        async def get_chat_administrators(self, chat_id, *, api_kwargs=None):
            assert chat_id == -100123
            assert api_kwargs == {"return_bots": True}
            return [SimpleNamespace(user=expected_user)]

    target, error = asyncio.run(bot.resolve_moderation_target(
        make_update(), SimpleNamespace(bot=FakeBot()), ["@im_bakabot"]
    ))

    assert target is expected_user
    assert error is None
