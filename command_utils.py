"""Small, dependency-free helpers shared by command handlers.

These helpers validate input before handlers call Telegram APIs. They deliberately
avoid changing command syntax or Telegram permission policy.
"""
import re

MAX_TELEGRAM_USER_ID = (1 << 63) - 1
USERNAME_RE = re.compile(r"^[a-z0-9_]{5,32}$")


def parse_target_argument(args):
    """Return (kind, value, error) for the first target argument.

    kind is "id" or "username". A missing or malformed target is reported
    without interpreting a later reason word as a username.
    """
    if not args:
        return None, None, "missing"
    raw = str(args[0]).strip()
    if not raw:
        return None, None, "missing"
    if raw.isdecimal():
        value = int(raw)
        if 0 < value <= MAX_TELEGRAM_USER_ID:
            return "id", value, None
        return None, None, "invalid"
    username = raw[1:] if raw.startswith("@") else raw
    username = username.lower()
    if USERNAME_RE.fullmatch(username):
        return "username", username, None
    return None, None, "invalid"


def is_group_chat(chat):
    """Whether a Telegram chat object represents a group or supergroup."""
    return bool(chat and getattr(chat, "type", None) in {"group", "supergroup"})


def is_admin_status(status):
    """Whether a Telegram member status grants group-admin status."""
    return status in {"administrator", "creator"}


def telegram_error_message(error, action="complete this request"):
    """Return a user-safe Telegram API error without exposing internals."""
    error_name = type(error).__name__.lower()
    if "retryafter" in error_name:
        return "Telegram is rate-limiting requests. Please try again shortly."
    if "timeout" in error_name or "timedout" in error_name or "network" in error_name:
        return "Telegram is temporarily unavailable. Please try again shortly."
    return f"Telegram could not {action}. Check the bot's permissions and try again."


def unique_command_names(names):
    """Return valid command names once, preserving their declared order."""
    seen = set()
    unique = []
    for raw_name in names:
        if raw_name is None:
            continue
        name = str(raw_name).strip().lower().lstrip("/")
        if name and name not in seen:
            seen.add(name)
            unique.append(name)
    return tuple(unique)
