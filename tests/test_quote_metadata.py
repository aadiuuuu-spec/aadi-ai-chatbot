"""Tests for persistent seven-day nested quote metadata."""
import sqlite3
from contextlib import contextmanager

import bot
import quote_metadata


def _database(monkeypatch):
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE quote_message_metadata(
        chat_id BIGINT NOT NULL, message_id BIGINT NOT NULL,
        reply_to_message_id BIGINT, sender_id BIGINT, sender_name TEXT NOT NULL,
        message_kind TEXT NOT NULL, preview TEXT NOT NULL,
        created_at DOUBLE PRECISION NOT NULL, expires_at DOUBLE PRECISION NOT NULL,
        PRIMARY KEY(chat_id, message_id))""")
    @contextmanager
    def connection():
        yield db
    monkeypatch.setattr(bot, "conn", connection)
    return db


def test_nested_parent_metadata_is_persisted_and_retrievable(monkeypatch):
    _database(monkeypatch)
    parent = {
        "message_id": 100, "chat": {"id": -1001},
        "from": {"id": 7, "first_name": "Parent"},
        "text": "Original parent message",
    }
    child = {
        "message_id": 101, "chat": {"id": -1001},
        "from": {"id": 8, "first_name": "Reply"},
        "text": "Nested reply", "reply_to_message": {"message_id": 100},
    }
    assert quote_metadata.store_message_metadata(parent, now=1000)
    assert quote_metadata.store_message_metadata(child, now=1001)
    assert quote_metadata.get_reply_parent_metadata(-1001, 101, now=1002) == {
        "sender_name": "Parent", "preview": "Original parent message",
    }


def test_metadata_expires_after_seven_days(monkeypatch):
    db = _database(monkeypatch)
    parent = {
        "message_id": 200, "chat": {"id": -1002},
        "from": {"id": 9, "first_name": "Expired"},
        "text": "Expired parent",
    }
    child = {
        "message_id": 201, "chat": {"id": -1002},
        "reply_to_message": {"message_id": 200}, "text": "Reply",
    }
    quote_metadata.store_message_metadata(parent, now=1000)
    quote_metadata.store_message_metadata(child, now=1001)
    assert quote_metadata.get_reply_parent_metadata(
        -1002, 201, now=1000 + quote_metadata.RETENTION_SECONDS + 1,
    ) is None


def test_message_metadata_stores_preview_not_full_message(monkeypatch):
    db = _database(monkeypatch)
    long_text = "x" * 1000
    quote_metadata.store_message_metadata({
        "message_id": 300, "chat": {"id": -1003},
        "from": {"id": 10, "first_name": "User"}, "text": long_text,
    }, now=2000)
    row = db.execute(
        "SELECT preview FROM quote_message_metadata WHERE chat_id=? AND message_id=?",
        (-1003, 300),
    ).fetchone()
    assert len(row["preview"]) == quote_metadata.MAX_PREVIEW_CHARS
    assert row["preview"] != long_text
