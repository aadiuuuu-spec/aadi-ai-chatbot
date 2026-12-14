from types import SimpleNamespace

from command_utils import (
    is_admin_status,
    is_group_chat,
    parse_target_argument,
    telegram_error_message,
    unique_command_names,
)


def test_parse_numeric_target():
    assert parse_target_argument(["123456789", "reason"]) == ("id", 123456789, None)


def test_parse_username_target_with_or_without_at():
    assert parse_target_argument(["@Valid_User", "reason"]) == ("username", "valid_user", None)
    assert parse_target_argument(["Valid_User"]) == ("username", "valid_user", None)


def test_target_parser_rejects_missing_invalid_and_out_of_range_values():
    assert parse_target_argument([]) == (None, None, "missing")
    assert parse_target_argument(["@abc"]) == (None, None, "invalid")
    assert parse_target_argument(["0"]) == (None, None, "invalid")
    assert parse_target_argument([str(1 << 63)]) == (None, None, "invalid")


def test_target_parser_does_not_scan_reason_arguments():
    assert parse_target_argument(["not-a-target", "@valid_name"]) == (None, None, "invalid")


def test_group_chat_and_admin_status_helpers():
    assert is_group_chat(SimpleNamespace(type="group"))
    assert is_group_chat(SimpleNamespace(type="supergroup"))
    assert not is_group_chat(SimpleNamespace(type="private"))
    assert not is_group_chat(None)
    assert is_admin_status("administrator")
    assert is_admin_status("creator")
    assert not is_admin_status("member")


def test_telegram_error_messages_are_safe_and_actionable():
    class RetryAfterError(Exception):
        pass

    class TimedOutError(Exception):
        pass

    assert "rate-limiting" in telegram_error_message(RetryAfterError()).lower()
    assert "temporarily unavailable" in telegram_error_message(TimedOutError()).lower()
    message = telegram_error_message(ValueError("secret token"), "resolve the target")
    assert "resolve the target" in message
    assert "secret token" not in message


def test_unique_command_names_removes_duplicates_and_preserves_order():
    assert unique_command_names(("kick", "mute", "filterlist", "filterlist", "/KICK", "  rules  ")) == (
        "kick", "mute", "filterlist", "rules"
    )


def test_unique_command_names_ignores_empty_entries():
    assert unique_command_names(("", "  ", None, "help")) == ("help",)
