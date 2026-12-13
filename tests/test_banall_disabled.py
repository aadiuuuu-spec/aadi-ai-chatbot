import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import bot


def test_banall_command_only_returns_disabled_notice():
    reply_text = AsyncMock()
    update = SimpleNamespace(
        effective_message=SimpleNamespace(reply_text=reply_text)
    )

    asyncio.run(bot.banall(update, SimpleNamespace()))

    reply_text.assert_awaited_once()
    message = reply_text.await_args.args[0]
    assert "/banall" in message
    assert "disabled" in message.lower()


@pytest.mark.parametrize("callback_data", ["banall:yes", "banall:no"])
def test_legacy_banall_callbacks_are_harmless(callback_data):
    answer = AsyncMock()
    query = SimpleNamespace(
        data=callback_data,
        answer=answer,
    )
    update = SimpleNamespace(callback_query=query)
    context = SimpleNamespace(
        bot=SimpleNamespace(
            get_chat_administrators=AsyncMock(),
            get_chat_member=AsyncMock(),
            ban_chat_member=AsyncMock(),
        )
    )

    asyncio.run(bot.banall_confirm(update, context))

    answer.assert_awaited_once_with(
        "/banall is temporarily disabled.",
        show_alert=True,
    )
    context.bot.get_chat_administrators.assert_not_awaited()
    context.bot.get_chat_member.assert_not_awaited()
    context.bot.ban_chat_member.assert_not_awaited()


def test_banall_handler_stays_registered_for_a_clear_legacy_response():
    # The legacy command remains in the handler map so existing users receive
    # a clear disabled notice rather than an unhandled-command response.
    source = open("bot.py", encoding="utf-8").read()
    assert '"banall":banall' in source
    assert 'CallbackQueryHandler(banall_confirm,pattern=r"^banall:(yes|no)$")' in source
