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


def test_mention_id_escapes_names_and_links_to_the_user():
    assert bot.mention_id(123, "Toy & Spirit") == (
        '<a href="tg://user?id=123">Toy &amp; Spirit</a>'
    )



def test_command_middleware_supports_synchronous_callbacks():
    class SyncBot:
        async def send_message(self, *args, **kwargs):
            return kwargs

        async def send_photo(self, *args, **kwargs):
            return kwargs

    called = []
    def sync_callback(update, context):
        called.append(update.effective_user.id)
        return None

    handler = CommandHandler("syncsample", sync_callback)
    fake_bot = SyncBot()
    application = SimpleNamespace(bot=fake_bot, handlers={0: [handler]})
    bot.install_command_mention_middleware(application)

    actor = SimpleNamespace(id=777, first_name="Sync User")
    update = SimpleNamespace(effective_user=actor)
    context = SimpleNamespace(bot=fake_bot)

    assert asyncio.run(handler.callback(update, context)) is None
    assert called == [777]
    assert bot._COMMAND_ACTOR.get() is None


def test_forget_group_user_removes_member_and_username_cache(monkeypatch):
    statements = []

    class FakeConnection:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params):
            statements.append((sql, params))

    monkeypatch.setattr(bot, "conn", lambda: FakeConnection())
    bot.forget_group_user(-100123, 456)

    assert statements == [
        ("DELETE FROM group_members WHERE chat_id=? AND user_id=?", (-100123, 456)),
        ("DELETE FROM group_usernames WHERE chat_id=? AND user_id=?", (-100123, 456)),
    ]



def test_group_message_tracking_callback_is_async_for_telegram_handler():
    import inspect

    assert inspect.iscoroutinefunction(bot.remember_group_message)



def test_designed_couple_card_skips_generic_command_actor_prefix():
    sent = []

    class FakeBot:
        async def send_message(self, *args, **kwargs):
            sent.append(("message", kwargs))
            return kwargs

        async def send_photo(self, *args, **kwargs):
            sent.append(("photo", kwargs))
            return kwargs

    async def couple_callback(update, context):
        await context.bot.send_photo(
            chat_id=1,
            photo=b"card",
            caption="<b>COUPLE MATCH</b>\\nMember A × Member B",
        )

    couple_callback._sam_skip_command_mention = True
    handler = CommandHandler("couples", couple_callback)
    fake_bot = FakeBot()
    application = SimpleNamespace(bot=fake_bot, handlers={0: [handler]})
    bot.install_command_mention_middleware(application)

    actor = SimpleNamespace(id=99, first_name="Aditya")
    asyncio.run(handler.callback(
        SimpleNamespace(effective_user=actor),
        SimpleNamespace(bot=fake_bot),
    ))

    assert sent[0][1]["caption"] == "<b>COUPLE MATCH</b>\\nMember A × Member B"
    assert "Aditya" not in sent[0][1]["caption"]


def test_start_welcome_embeds_clickable_stylized_user_name():
    actor = SimpleNamespace(id=123456, first_name="⎯꯭‌𝐀⃪ᴅ‌𝛊፝֟ʈʏ⃖ʌ‌ا‌ا🍁ᚚᚖᚗ")
    text = bot.build_start_welcome_text(
        {"coins": 3246, "level": 1, "streak": 2},
        actor,
    )

    assert (
        '<a href="tg://user?id=123456">'
        '⎯꯭‌𝐀⃪ᴅ‌𝛊፝֟ʈʏ⃖ʌ‌ا‌ا🍁ᚚᚖᚗ</a>'
    ) in text
    assert "ʜᴇʏ," in text
    assert ". ᴡᴇʟᴄᴏᴍᴇ ᴛᴏ sᴀᴍ." in text
