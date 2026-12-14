import asyncio
from types import SimpleNamespace

import bot


class FakeMessage:
    def __init__(self, text="", reply_to_message=None):
        self.text = text
        self.reply_to_message = reply_to_message
        self.entities = []
        self.sent = []

    async def reply_text(self, text, **kwargs):
        self.sent.append((text, kwargs))


class FakeConnection:
    def __init__(self, select_rows=None, rowcount=1):
        self.calls = []
        self.select_rows = list(select_rows or [])
        self.rowcount = rowcount

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql, params=()):
        self.calls.append((sql, params))
        if "SELECT reason,last_notice_at FROM afk_status" in sql:
            row = self.select_rows.pop(0) if self.select_rows else None
            return SimpleNamespace(fetchone=lambda: row)
        if sql.startswith("DELETE FROM afk_status"):
            return SimpleNamespace(rowcount=self.rowcount)
        return SimpleNamespace(rowcount=self.rowcount)


def test_afk_saves_reason_for_group(monkeypatch):
    db = FakeConnection()
    monkeypatch.setattr(bot, "conn", lambda: db)
    actor = SimpleNamespace(id=101, first_name="Member", full_name="Member")
    chat = SimpleNamespace(id=-100123, type="supergroup")
    msg = FakeMessage("/afk lunch")
    update = SimpleNamespace(effective_message=msg, effective_chat=chat, effective_user=actor)
    ctx = SimpleNamespace(args=["lunch"])

    asyncio.run(bot.afk(update, ctx))

    assert any("INSERT INTO afk_status" in sql for sql, _ in db.calls)
    assert "ʟᴜɴᴄʜ" in msg.sent[0][0]


def test_afk_is_group_only():
    msg = FakeMessage("/afk")
    update = SimpleNamespace(
        effective_message=msg,
        effective_chat=SimpleNamespace(id=101, type="private"),
        effective_user=SimpleNamespace(id=101, first_name="Member", full_name="Member"),
    )
    asyncio.run(bot.afk(update, SimpleNamespace(args=[])))
    assert "ɢʀᴏᴜᴘ" in msg.sent[0][0]


def test_back_clears_saved_afk_status(monkeypatch):
    db = FakeConnection(rowcount=1)
    monkeypatch.setattr(bot, "conn", lambda: db)
    actor = SimpleNamespace(id=101, first_name="Member")
    msg = FakeMessage("/back")
    update = SimpleNamespace(
        effective_message=msg,
        effective_chat=SimpleNamespace(id=-100123, type="supergroup"),
        effective_user=actor,
    )

    asyncio.run(bot.back(update, SimpleNamespace(args=[])))

    assert any("DELETE FROM afk_status" in sql for sql, _ in db.calls)
    assert "ᴄʟᴇᴀʀᴇᴅ" in msg.sent[0][0]


def test_afk_notice_is_sent_for_replied_member_once_per_cooldown(monkeypatch):
    db = FakeConnection(select_rows=[{"reason": "lunch", "last_notice_at": 0}])
    monkeypatch.setattr(bot, "conn", lambda: db)
    monkeypatch.setattr(bot, "group_state", lambda *args, **kwargs: "[]" if args[1] == "blacklist" else "{}")
    actor = SimpleNamespace(id=1, first_name="Sender")
    away = SimpleNamespace(id=2, first_name="Away", full_name="Away")
    msg = FakeMessage("Where are you?", reply_to_message=SimpleNamespace(from_user=away))
    update = SimpleNamespace(
        effective_message=msg,
        effective_chat=SimpleNamespace(id=-100123, type="supergroup"),
        effective_user=actor,
    )

    asyncio.run(bot.group_text_tools(update, SimpleNamespace()))

    assert any("is currently AFK" in text and "lunch" in text for text, _ in msg.sent)
    assert any("UPDATE afk_status SET last_notice_at" in sql for sql, _ in db.calls)


def test_group_notes_save_get_and_list(monkeypatch):
    state = {}
    def fake_group_state(chat_id, key, value=None, write=False):
        if write:
            state[key] = value
        return state.get(key, "")
    monkeypatch.setattr(bot, "group_state", fake_group_state)
    async def admin_ok(*args, **kwargs):
        return True
    monkeypatch.setattr(bot, "group_admin", admin_ok)

    actor = SimpleNamespace(id=1, first_name="Admin")
    chat = SimpleNamespace(id=-100123, type="supergroup")

    save_msg = FakeMessage("/save welcome Hello everyone")
    save_update = SimpleNamespace(effective_message=save_msg, effective_chat=chat, effective_user=actor)
    asyncio.run(bot.group_tools(save_update, SimpleNamespace(args=["welcome", "Hello", "everyone"])))
    assert "welcome" in state["notes"]

    get_msg = FakeMessage("/get welcome")
    get_update = SimpleNamespace(effective_message=get_msg, effective_chat=chat, effective_user=actor)
    asyncio.run(bot.group_tools(get_update, SimpleNamespace(args=["welcome"])))
    assert "Hello everyone" in get_msg.sent[0][0]

    list_msg = FakeMessage("/notes")
    list_update = SimpleNamespace(effective_message=list_msg, effective_chat=chat, effective_user=actor)
    asyncio.run(bot.group_tools(list_update, SimpleNamespace(args=[])))
    assert "welcome" in list_msg.sent[0][0]


def test_endgame_clears_all_in_memory_games_for_current_group(monkeypatch):
    async def admin_ok(*args, **kwargs):
        return True
    monkeypatch.setattr(bot, "group_admin", admin_ok)
    bot.GAMES[( -100123, 555)] = {"test": True}
    bot.GAMES[-100123] = {"legacy": True}
    bot.GAMES[(-100999, 777)] = {"other_group": True}

    msg = FakeMessage("/endgame")
    update = SimpleNamespace(
        effective_message=msg,
        effective_chat=SimpleNamespace(id=-100123, type="supergroup"),
        effective_user=SimpleNamespace(id=1, first_name="Admin"),
    )
    ctx = SimpleNamespace(args=[], bot=SimpleNamespace(id=999))

    try:
        asyncio.run(bot.group_tools(update, ctx))
        assert (-100123, 555) not in bot.GAMES
        assert -100123 not in bot.GAMES
        assert (-100999, 777) in bot.GAMES
        assert "ɢᴀᴍᴇ" in msg.sent[0][0]
    finally:
        bot.GAMES.pop((-100123, 555), None)
        bot.GAMES.pop(-100123, None)
        bot.GAMES.pop((-100999, 777), None)


def test_help_guide_matches_verified_command_syntax(monkeypatch):
    monkeypatch.setattr(bot, "touch", lambda _user: None)
    msg = FakeMessage("/help")
    update = SimpleNamespace(
        effective_message=msg,
        effective_user=SimpleNamespace(id=1, first_name="Member"),
    )

    asyncio.run(bot.help_cmd(update, SimpleNamespace()))

    guide = msg.sent[0][0]
    assert "/about or /info" in guide
    assert "/ctag new_tag" in guide
    assert "/join" in guide and "inactive" in guide
    assert "/report" in guide and "Reply to a member" in guide
    assert "/broadcast" in guide and "Owner-only" in guide



def test_telegram_command_menu_keeps_core_and_sticker_commands(monkeypatch):
    class FakeBot:
        def __init__(self):
            self.menus = []
        async def get_me(self):
            return SimpleNamespace(username="sam_test_bot")
        async def set_my_commands(self, commands, scope=None):
            self.menus.append((scope, commands))

    class FakeApplication:
        def __init__(self):
            self.bot = FakeBot()
            self.handlers = {}

    app = FakeApplication()
    asyncio.run(bot.set_sam_commands(app))

    assert len(app.bot.menus) == 3
    for _, commands in app.bot.menus:
        names = {command.command for command in commands}
        assert len(commands) <= 100
        assert {"start", "help", "myid", "groupinfo", "afk", "back",
                "save", "get", "notes", "unban", "q", "sticker",
                "own", "pack", "stickerhelp"} <= names
