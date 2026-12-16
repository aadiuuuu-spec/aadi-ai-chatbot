import asyncio
from types import SimpleNamespace

import bot
from telegram.ext import CommandHandler


def test_command_actor_prefix_is_a_clickable_html_mention():
    actor = SimpleNamespace(id=42, first_name="A&B")
    result = bot._prefix_command_actor("<b>Done</b>", actor)

    assert result == '<a href="tg://user?id=42">A&amp;B</a>\n<b>Done</b>'


def test_command_actor_prefix_does_not_duplicate_existing_mention():
    actor = SimpleNamespace(id=42, first_name="Aadi")
    existing = bot.mention(actor) + "\nAlready tagged"

    assert bot._prefix_command_actor(existing, actor) == existing


def test_command_handler_send_message_and_photo_caption_include_invoker():
    sent = []

    class FakeBot:
        async def send_message(self, *args, **kwargs):
            sent.append(("message", args, kwargs))
            return kwargs

        async def send_photo(self, *args, **kwargs):
            sent.append(("photo", args, kwargs))
            return kwargs

    async def callback(update, context):
        await context.bot.send_message(chat_id=1, text="<b>Command result</b>")
        await context.bot.send_photo(chat_id=1, photo=b"image", caption="<b>Couple match</b>")

    handler = CommandHandler("sample", callback)
    fake_bot = FakeBot()
    application = SimpleNamespace(bot=fake_bot, handlers={0: [handler]})
    bot.install_command_mention_middleware(application)

    actor = SimpleNamespace(id=99, first_name="Test User")
    wrapped_update = SimpleNamespace(effective_user=actor)
    context = SimpleNamespace(bot=fake_bot)
    asyncio.run(handler.callback(wrapped_update, context))

    expected = '<a href="tg://user?id=99">Test User</a>\n'
    assert sent[0][2]["text"] == expected + "<b>Command result</b>"
    assert sent[1][2]["caption"] == expected + "<b>Couple match</b>"



def test_couple_member_names_are_clickable_mentions_from_stored_ids():
    first = bot.mention_id(101, "Toy & Co")
    second = bot.mention_id(202, "Spirit")

    assert first == '<a href="tg://user?id=101">Toy &amp; Co</a>'
    assert second == '<a href="tg://user?id=202">Spirit</a>'
