import sqlite3

import bot


def test_sqlite_schema_initializes_and_migrates_idempotently(monkeypatch, tmp_path):
    database_path = tmp_path / "disha.sqlite3"
    monkeypatch.setattr(bot, "DATABASE_URL", "")
    monkeypatch.setattr(bot, "DB_PATH", str(database_path))

    bot.init()
    bot.init()

    connection = bot.conn()
    with connection as db:
        columns = {
            row["name"]
            for row in db.execute("PRAGMA table_info(number_games)").fetchall()
        }
        assert "message_id" in columns
        tables = {row["name"] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert "processed_telegram_updates" in tables
        group_columns = {
            row["name"]
            for row in db.execute("PRAGMA table_info(group_messages)").fetchall()
        }
        assert "forward_metadata_json" in group_columns

    # The connection context manager must release the SQLite file handle.
    try:
        connection.execute("SELECT 1")
    except sqlite3.ProgrammingError:
        pass
    else:
        raise AssertionError("SQLite connection remained open after context exit")



def test_vercel_requires_shared_postgres(monkeypatch):
    monkeypatch.setattr(bot, "DATABASE_URL", "")
    monkeypatch.setenv("VERCEL", "1")

    try:
        bot.conn()
    except RuntimeError as exc:
        assert "DATABASE_URL is required" in str(exc)
    else:
        raise AssertionError("Vercel must not silently fall back to instance-local SQLite")
