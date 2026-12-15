"""Minimal persistent Telegram message metadata for nested /q r previews.

Only sender labels, reply IDs, message kind, and a short preview are stored.
Rows expire after seven days. Production storage is the shared PostgreSQL DB;
SQLite remains limited to local development and tests through bot.conn().
"""
import time

RETENTION_SECONDS = 7 * 24 * 60 * 60
MAX_PREVIEW_CHARS = 180


def _database_connection():
    # Lazy import avoids a bot <-> helper import cycle.
    from bot import conn
    return conn()


def _message_kind(message):
    for key, label in (
        ("photo", "Photo"), ("video", "Video"), ("animation", "Animation"),
        ("video_note", "Video message"), ("voice", "Voice message"),
        ("audio", "Audio"), ("document", "File"), ("sticker", "Sticker"),
        ("location", "Location"), ("venue", "Location"),
        ("contact", "Contact"), ("poll", "Poll"),
    ):
        if message.get(key):
            return label
    return "Text"


def store_message_metadata(message, *, now=None):
    """Persist metadata for an incoming Telegram message, never its full body."""
    if not isinstance(message, dict):
        return False
    chat_id = (message.get("chat") or {}).get("id")
    message_id = message.get("message_id")
    if chat_id is None or message_id is None:
        return False

    sender = message.get("from") or message.get("sender_chat") or {}
    first = sender.get("first_name") or sender.get("title") or ""
    last = sender.get("last_name") or ""
    sender_name = " ".join(part for part in (first, last) if part).strip()[:80]
    reply = message.get("reply_to_message") or {}
    preview = (message.get("text") or message.get("caption") or "").strip()
    if not preview:
        preview = _message_kind(message)
    preview = preview[:MAX_PREVIEW_CHARS]
    timestamp = float(now if now is not None else time.time())
    expires_at = timestamp + RETENTION_SECONDS

    with _database_connection() as db:
        db.execute(
            """INSERT INTO quote_message_metadata
               (chat_id, message_id, reply_to_message_id, sender_id,
                sender_name, message_kind, preview, created_at, expires_at)
               VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(chat_id, message_id) DO UPDATE SET
                 reply_to_message_id=excluded.reply_to_message_id,
                 sender_id=excluded.sender_id, sender_name=excluded.sender_name,
                 message_kind=excluded.message_kind, preview=excluded.preview,
                 created_at=excluded.created_at, expires_at=excluded.expires_at""",
            (
                int(chat_id), int(message_id),
                int(reply["message_id"]) if reply.get("message_id") is not None else None,
                int(sender["id"]) if sender.get("id") is not None else None,
                sender_name or "Telegram User", _message_kind(message), preview,
                timestamp, expires_at,
            ),
        )
        # Opportunistic bounded cleanup; lookup also rejects expired rows.
        if int(message_id) % 100 == 0:
            db.execute("DELETE FROM quote_message_metadata WHERE expires_at <= ?", (timestamp,))
    return True


def get_reply_parent_metadata(chat_id, message_id, *, now=None):
    """Return the stored parent of a message, if both records are still fresh."""
    timestamp = float(now if now is not None else time.time())
    with _database_connection() as db:
        row = db.execute(
            """SELECT reply_to_message_id FROM quote_message_metadata
               WHERE chat_id=? AND message_id=? AND expires_at>?""",
            (int(chat_id), int(message_id), timestamp),
        ).fetchone()
        if not row:
            return None
        parent_id = row["reply_to_message_id"] if hasattr(row, "keys") else row[0]
        if parent_id is None:
            return None
        parent = db.execute(
            """SELECT sender_name, message_kind, preview FROM quote_message_metadata
               WHERE chat_id=? AND message_id=? AND expires_at>?""",
            (int(chat_id), int(parent_id), timestamp),
        ).fetchone()
        if not parent:
            return None
        if hasattr(parent, "keys"):
            data = dict(parent)
        else:
            data = {
                "sender_name": parent[0], "message_kind": parent[1],
                "preview": parent[2],
            }
        label = data.get("preview") or data.get("message_kind") or "Message"
        sender_name = data.get("sender_name") or "Telegram User"
        return {"sender_name": sender_name, "preview": label[:MAX_PREVIEW_CHARS]}
