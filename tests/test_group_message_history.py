from types import SimpleNamespace
import asyncio

import bot


class FakeResult:
    def __init__(self, row=None):
        self.row = row

    def fetchone(self):
        return self.row


class FakeConnection:
    def __init__(self, row=None):
        self.row = row
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql, params=()):
        self.calls.append((sql, params))
        return FakeResult(self.row)


def test_remember_group_message_persists_reply_context(monkeypatch):
    db = FakeConnection()
    monkeypatch.setattr(bot, "conn", lambda: db)
    monkeypatch.setattr(bot.time, "time", lambda: 2_000_000_000)
    sender = SimpleNamespace(
        id=42, full_name="Group Member", first_name="Group", is_bot=False,
    )
    parent = SimpleNamespace(message_id=123)
    message = SimpleNamespace(
        message_id=456, chat_id=-100123, from_user=sender,
        reply_to_message=parent, reply_to_message_id=123,
        text="A retained group message", caption=None,
    )
    chat = SimpleNamespace(id=-100123, type="supergroup")
    update = SimpleNamespace(effective_message=message, effective_chat=chat)

    asyncio.run(bot.remember_group_message(update, None))

    sql, params = db.calls[0]
    assert "INSERT INTO group_messages" in sql
    assert params == (
        -100123, 456, 123, 42, "Group Member",
        "A retained group message", "[]", 2_000_000_000,
    )


def test_group_message_lookup_enforces_seven_day_retention(monkeypatch):
    expected = {
        "chat_id": -100123, "msg_id": 456, "reply_to_id": 123,
        "user_id": 42, "name": "Group Member", "text": "Hello",
        "created_at": 2_000_000_000,
    }
    db = FakeConnection(expected)
    monkeypatch.setattr(bot, "conn", lambda: db)
    monkeypatch.setattr(bot.time, "time", lambda: 2_000_000_000)

    assert bot.get_group_message(-100123, 456) == expected
    sql, params = db.calls[0]
    assert "created_at>=?" in sql
    assert params == (-100123, 456, 2_000_000_000 - 7 * 86400)


def test_remember_group_message_caches_bot_username_without_retaining_bot_message(monkeypatch):
    db = FakeConnection()
    monkeypatch.setattr(bot, "conn", lambda: db)
    monkeypatch.setattr(bot.time, "time", lambda: 2_000_000_000)
    sender = SimpleNamespace(
        id=987654, first_name="Baka Bot", username="im_bakabot", is_bot=True,
    )
    message = SimpleNamespace(
        message_id=789, chat_id=-100123, from_user=sender,
        reply_to_message=None, reply_to_message_id=None,
        text="/somebotcommand", caption=None,
    )
    update = SimpleNamespace(
        effective_message=message,
        effective_chat=SimpleNamespace(id=-100123, type="supergroup"),
    )

    asyncio.run(bot.remember_group_message(update, None))

    sql_statements = [sql for sql, _ in db.calls]
    assert not any("INSERT INTO group_messages" in sql for sql in sql_statements)
    assert any("INSERT INTO group_usernames" in sql for sql in sql_statements)
