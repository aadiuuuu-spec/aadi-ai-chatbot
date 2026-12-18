import asyncio
from types import SimpleNamespace

import bot


class FakeMessage:
    def __init__(self, text="", reply_to_message=None):
        self.text = text
        self.reply_to_message = reply_to_message
        self.entities = []
        self.sent = []
        self.deleted = False

    async def delete(self):
        self.deleted = True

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
                "own", "pack", "stickerhelp", "scramble", "guess", "wordchain", "stopgame", "lock", "unlock"} <= names


class FakeNumberGameConnection:
    def __init__(self, game=None, delete_rowcount=1):
        self.game = dict(game) if game else None
        self.delete_rowcount = delete_rowcount
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql, params=()):
        self.calls.append((sql, params))
        if sql.startswith("SELECT * FROM number_games"):
            row = dict(self.game) if self.game else None
            return SimpleNamespace(fetchone=lambda: row)
        if sql.startswith("DELETE FROM number_games"):
            if self.delete_rowcount:
                self.game = None
            return SimpleNamespace(rowcount=self.delete_rowcount)
        return SimpleNamespace(rowcount=1)


def number_game_row(secret=456, low=100, high=999, guesses_left=12):
    return {
        "chat_id": -100123,
        "secret": secret,
        "low": low,
        "high": high,
        "guesses_left": guesses_left,
        "created_at": 1,
        "message_id": 88,
    }


def test_number_guess_without_argument_shows_active_round(monkeypatch):
    db = FakeNumberGameConnection(number_game_row(low=321, high=789, guesses_left=7))
    monkeypatch.setattr(bot, "conn", lambda: db)
    monkeypatch.setattr(bot, "remember_active_group", lambda chat: None)
    msg = FakeMessage("/g")
    update = SimpleNamespace(
        effective_message=msg,
        effective_chat=SimpleNamespace(id=-100123, type="supergroup"),
        effective_user=SimpleNamespace(id=101, first_name="Player"),
    )

    asyncio.run(bot.number_guess(update, SimpleNamespace(args=[])))

    assert "321–789" in msg.sent[0][0]
    assert "7" in msg.sent[0][0]
    assert "/g 456" in msg.sent[0][0]


def test_number_guess_awards_winner_once_and_ends_round(monkeypatch):
    db = FakeNumberGameConnection(number_game_row(secret=456))
    monkeypatch.setattr(bot, "conn", lambda: db)
    monkeypatch.setattr(bot, "remember_active_group", lambda chat: None)
    monkeypatch.setattr(bot, "touch", lambda user: None)
    monkeypatch.setattr(bot, "mention", lambda user: f'<a href="tg://user?id={user.id}">Player</a>')
    actor = SimpleNamespace(id=101, first_name="Player")
    msg = FakeMessage("/g 456")
    update = SimpleNamespace(
        effective_message=msg,
        effective_chat=SimpleNamespace(id=-100123, type="supergroup"),
        effective_user=actor,
    )

    asyncio.run(bot.number_guess(update, SimpleNamespace(args=["456"])))

    assert any(sql.startswith("DELETE FROM number_games") for sql, _ in db.calls)
    assert any("UPDATE users SET coins=coins+2400" in sql for sql, _ in db.calls)
    assert "2,400" in msg.sent[0][0] and "ᴄᴏɪɴs" in msg.sent[0][0]


def test_number_guess_rejects_non_ascii_or_malformed_input(monkeypatch):
    db = FakeNumberGameConnection(number_game_row())
    monkeypatch.setattr(bot, "conn", lambda: db)
    monkeypatch.setattr(bot, "remember_active_group", lambda chat: None)
    msg = FakeMessage("/g 4.56")
    update = SimpleNamespace(
        effective_message=msg,
        effective_chat=SimpleNamespace(id=-100123, type="supergroup"),
        effective_user=SimpleNamespace(id=101, first_name="Player"),
    )

    asyncio.run(bot.number_guess(update, SimpleNamespace(args=["4.56"])))

    assert "/g 456" in msg.sent[0][0] and "ᴜsᴀɢᴇ" in msg.sent[0][0]
    assert not any(sql.startswith("DELETE FROM number_games") for sql, _ in db.calls)


def test_professional_report_escapes_untrusted_values():
    report = bot.professional_report(
        "CHAT INTELLIGENCE REPORT",
        [("Identity", [("Title", "<script>alert(1)</script>")])],
    )

    assert "&lt;script&gt;" in report
    assert "<script>" not in report


def test_cron_endpoint_forwards_force_and_returns_delivery_metrics(monkeypatch):
    import api.cron as cron

    calls = []
    lifecycle = {"database": 0, "initialized": 0, "shutdown": 0}

    class FakeBot:
        async def initialize(self):
            lifecycle["initialized"] += 1

        async def shutdown(self):
            lifecycle["shutdown"] += 1

    monkeypatch.setenv("CRON_SECRET", "test-secret")
    monkeypatch.setattr(cron, "TOKEN", "test-token")
    monkeypatch.setattr(cron, "init", lambda: lifecycle.__setitem__("database", 1))
    monkeypatch.setattr(cron, "Bot", lambda token: FakeBot())

    async def fake_send(bot_instance, force=False):
        assert isinstance(bot_instance, FakeBot)
        calls.append(force)
        return {"registered_groups": 2, "delivered": 2, "skipped": 0, "failed": 0}

    monkeypatch.setattr(cron, "send_auto_number_games", fake_send)

    result = asyncio.run(cron.cron_number_games("Bearer test-secret", force=True))

    assert calls == [True]
    assert result["delivered"] == 2
    assert result["failed"] == 0
    assert lifecycle == {"database": 1, "initialized": 1, "shutdown": 1}


def test_number_guess_wrong_attempt_updates_range_and_reports_remaining(monkeypatch):
    db = FakeNumberGameConnection(number_game_row(secret=456, low=100, high=999, guesses_left=4))
    monkeypatch.setattr(bot, "conn", lambda: db)
    monkeypatch.setattr(bot, "remember_active_group", lambda chat: None)
    monkeypatch.setattr(bot, "touch", lambda user: None)
    player = SimpleNamespace(id=101, first_name="Player", full_name="Player")
    msg = FakeMessage("/g 300")
    update = SimpleNamespace(
        effective_message=msg,
        effective_chat=SimpleNamespace(id=-100123, type="supergroup"),
        effective_user=player,
    )

    asyncio.run(bot.number_guess(update, SimpleNamespace(args=["300"])))

    update_calls = [(sql, params) for sql, params in db.calls if sql.startswith("UPDATE number_games")]
    assert update_calls
    assert update_calls[0][1][:3] == (301, 999, 3)
    assert "301–999" in msg.sent[0][0]
    assert "3" in msg.sent[0][0]
    assert "ʜɪɢʜᴇʀ" in msg.sent[0][0]


def test_number_guess_rejects_outside_current_range_without_changing_round(monkeypatch):
    db = FakeNumberGameConnection(number_game_row(secret=456, low=300, high=600, guesses_left=5))
    monkeypatch.setattr(bot, "conn", lambda: db)
    monkeypatch.setattr(bot, "remember_active_group", lambda chat: None)
    msg = FakeMessage("/g 200")
    update = SimpleNamespace(
        effective_message=msg,
        effective_chat=SimpleNamespace(id=-100123, type="supergroup"),
        effective_user=SimpleNamespace(id=101, first_name="Player"),
    )

    asyncio.run(bot.number_guess(update, SimpleNamespace(args=["200"])))

    assert "300–600" in msg.sent[0][0]
    assert not any(sql.startswith("UPDATE number_games") or sql.startswith("DELETE FROM number_games") for sql, _ in db.calls)


def test_number_guess_requires_exactly_one_argument(monkeypatch):
    db = FakeNumberGameConnection(number_game_row())
    monkeypatch.setattr(bot, "conn", lambda: db)
    monkeypatch.setattr(bot, "remember_active_group", lambda chat: None)
    msg = FakeMessage("/g 456 extra")
    update = SimpleNamespace(
        effective_message=msg,
        effective_chat=SimpleNamespace(id=-100123, type="supergroup"),
        effective_user=SimpleNamespace(id=101, first_name="Player"),
    )

    asyncio.run(bot.number_guess(update, SimpleNamespace(args=["456", "extra"])))

    assert "/g 456" in msg.sent[0][0] and "ᴜsᴀɢᴇ" in msg.sent[0][0]
    assert not any(sql.startswith("UPDATE number_games") or sql.startswith("DELETE FROM number_games") for sql, _ in db.calls)


def test_auto_number_game_keeps_previous_round_if_announcement_fails(monkeypatch):
    class CronConnection:
        def __init__(self):
            self.calls = []
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def execute(self, sql, params=()):
            self.calls.append((sql, params))
            if sql.startswith("SELECT chat_id FROM active_groups"):
                return SimpleNamespace(fetchall=lambda: [{"chat_id": -100123}])
            return SimpleNamespace(rowcount=1)

    db = CronConnection()
    monkeypatch.setattr(bot, "conn", lambda: db)
    monkeypatch.setattr(bot.time, "time", lambda: 180000)
    monkeypatch.setattr(bot.random, "randint", lambda low, high: 456)
    monkeypatch.setattr(bot, "render_number_game_thumbnail", lambda: __import__("PIL.Image", fromlist=["Image"]).new("RGB", (20, 20)))
    monkeypatch.setattr(bot, "group_state", lambda *args, **kwargs: "")
    class FailingBot:
        async def send_photo(self, *args, **kwargs):
            raise RuntimeError("temporary Telegram network error")

    result = asyncio.run(bot.send_auto_number_games(FailingBot()))

    assert result == {"registered_groups": 1, "delivered": 0, "skipped": 0, "failed": 1}
    assert not any(sql.startswith("INSERT INTO number_games") for sql, _ in db.calls)


def test_auto_number_game_persists_round_only_after_telegram_delivery(monkeypatch):
    events = []
    class CronConnection:
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def execute(self, sql, params=()):
            if sql.startswith("SELECT chat_id FROM active_groups"):
                return SimpleNamespace(fetchall=lambda: [{"chat_id": -100123}])
            if sql.startswith("INSERT INTO number_games"):
                events.append("persist")
            return SimpleNamespace(rowcount=1)

    monkeypatch.setattr(bot, "conn", CronConnection)
    monkeypatch.setattr(bot.time, "time", lambda: 180000)
    monkeypatch.setattr(bot.random, "randint", lambda low, high: 456)
    monkeypatch.setattr(bot, "render_number_game_thumbnail", lambda: __import__("PIL.Image", fromlist=["Image"]).new("RGB", (20, 20)))
    state = {}
    def fake_group_state(chat_id, key, value=None, write=False):
        if write:
            state[key] = value
        return state.get(key, "")
    monkeypatch.setattr(bot, "group_state", fake_group_state)

    class SuccessfulBot:
        async def send_photo(self, *args, **kwargs):
            events.append("send")
            return SimpleNamespace(message_id=789)
        async def delete_message(self, **kwargs):
            events.append("delete-old")

    result = asyncio.run(bot.send_auto_number_games(SuccessfulBot()))

    assert events.index("send") < events.index("persist")
    assert result == {"registered_groups": 1, "delivered": 1, "skipped": 0, "failed": 0}
    assert state["last_number_game_message_id"] == "789"


def test_professional_report_keeps_sections_and_escapes_each_value():
    report = bot.professional_report(
        "CHAT INTELLIGENCE REPORT",
        [
            ("Identity", [("Title", "A & B"), ("ID", -100123)]),
            ("Security", [("Protection", "Disabled")]),
        ],
        "Telegram data only.",
    )

    assert "<b>Identity</b>" in report
    assert "A &amp; B" in report
    assert "-100123" in report
    assert "<b>Security</b>" in report
    assert "Telegram data only." in report



def test_safe_group_tools_does_not_retry_ambiguous_network_failure(monkeypatch):
    async def fail_group_tools(*args, **kwargs):
        raise bot.NetworkError("connection timed out")

    monkeypatch.setattr(bot, "group_tools", fail_group_tools)
    msg = FakeMessage("/truth")
    update = SimpleNamespace(
        effective_message=msg,
        effective_chat=SimpleNamespace(id=-100123, type="supergroup"),
        effective_user=SimpleNamespace(id=101, first_name="Member"),
        update_id=456,
    )

    asyncio.run(bot.safe_group_tools(update, SimpleNamespace(args=[])))

    assert msg.sent == []



def test_couple_visual_name_removes_unsupported_glyphs_and_fits_card():
    from PIL import ImageFont
    font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 24)
    fancy = "⎯꯭‌𝐀⃪ᴅ‌𝛊፝֟ʈʏ⃖ʌ‌ا‌ا🍁ᚚᚖᚗ"
    visual = bot._couple_visual_name(fancy, font, max_width=360)
    assert visual
    assert "□" not in visual
    assert font.getlength(visual) <= 360
    assert visual != fancy


def test_couples_card_renders_missing_photos_and_decorative_names():
    fancy_one = "⎯꯭‌𝐀⃪ᴅ‌𝛊፝֟ʈʏ⃖ʌ‌ا‌ا🍁ᚚᚖᚗ"
    fancy_two = "ꜱ ᴀ ᴍ ꪜ"
    card = bot.build_couple_card(fancy_one, fancy_two, None, None, 89, "A surprising pair")
    assert card.size == (1280, 960)
    assert card.mode == "RGB"


def test_chat_game_scramble_awards_30_coins_only_after_correct_answer(monkeypatch):
    import json
    state = {}
    monkeypatch.setattr(bot, "group_state", lambda chat_id, key, value=None, write=False: state.update({key: value}) if write else state.get(key))
    monkeypatch.setattr(bot.random, "choice", lambda values: "planet")
    monkeypatch.setattr(bot.random, "shuffle", lambda letters: letters.reverse())
    monkeypatch.setattr(bot, "touch", lambda actor: None)
    db = FakeConnection()
    monkeypatch.setattr(bot, "conn", lambda: db)
    actor = SimpleNamespace(id=101, first_name="Player")
    chat = SimpleNamespace(id=-100123, type="supergroup")
    start = FakeMessage("/scramble")
    update = SimpleNamespace(effective_message=start, effective_chat=chat, effective_user=actor)
    asyncio.run(bot.chat_game_command(update, SimpleNamespace(args=[])))
    assert json.loads(state["chat_game"])["type"] == "scramble"

    answer = FakeMessage("planet")
    answer_update = SimpleNamespace(effective_message=answer, effective_chat=chat, effective_user=actor)
    import pytest
    with pytest.raises(bot.ApplicationHandlerStop):
        asyncio.run(bot.chat_game_text(answer_update, SimpleNamespace()))
    assert state["chat_game"] == ""
    assert any("UPDATE users SET coins=coins+?" in sql and params == (30, 101) for sql, params in db.calls)


def test_chat_game_one_active_game_per_chat_and_private_no_coin_award(monkeypatch):
    import json
    state = {}
    monkeypatch.setattr(bot, "group_state", lambda chat_id, key, value=None, write=False: state.update({key: value}) if write else state.get(key))
    monkeypatch.setattr(bot.random, "randint", lambda low, high: 42)
    private = SimpleNamespace(id=101, type="private")
    actor = SimpleNamespace(id=101, first_name="Player")
    first = FakeMessage("/guess")
    update = SimpleNamespace(effective_message=first, effective_chat=private, effective_user=actor)
    asyncio.run(bot.chat_game_command(update, SimpleNamespace(args=[])))
    assert json.loads(state["chat_game"]) == {"type": "guess", "secret": 42}

    second = FakeMessage("/wordchain")
    second_update = SimpleNamespace(effective_message=second, effective_chat=private, effective_user=actor)
    asyncio.run(bot.chat_game_command(second_update, SimpleNamespace(args=[])))
    assert json.loads(state["chat_game"])["type"] == "guess"
    assert "ek hi game" in second.sent[0][0].lower()


def test_wordchain_rejects_same_player_twice_and_accepts_valid_chain(monkeypatch):
    import json
    state = {"chat_game": json.dumps({"type": "wordchain", "last_word": "tiger", "last_user": 101, "used": ["tiger"]})}
    monkeypatch.setattr(bot, "group_state", lambda chat_id, key, value=None, write=False: state.update({key: value}) if write else state.get(key))
    monkeypatch.setattr(bot, "touch", lambda actor: None)
    db = FakeConnection()
    monkeypatch.setattr(bot, "conn", lambda: db)
    chat = SimpleNamespace(id=-100123, type="supergroup")

    same = FakeMessage("river")
    same_update = SimpleNamespace(effective_message=same, effective_chat=chat, effective_user=SimpleNamespace(id=101, first_name="A"))
    import pytest
    with pytest.raises(bot.ApplicationHandlerStop):
        asyncio.run(bot.chat_game_text(same_update, SimpleNamespace()))
    assert json.loads(state["chat_game"])["last_word"] == "tiger"

    other = FakeMessage("river")
    other_update = SimpleNamespace(effective_message=other, effective_chat=chat, effective_user=SimpleNamespace(id=202, first_name="B"))
    with pytest.raises(bot.ApplicationHandlerStop):
        asyncio.run(bot.chat_game_text(other_update, SimpleNamespace()))
    assert json.loads(state["chat_game"])["last_word"] == "river"
    assert any(params == (5, 202) for sql, params in db.calls if "UPDATE users SET coins=coins+?" in sql)


def test_setrules_without_text_clears_saved_rules_and_lock_links_is_admin_only(monkeypatch):
    state = {"rules": "Old rules"}
    calls = []
    def fake_state(chat_id, key, value=None, write=False):
        if write:
            state[key] = value
        return state.get(key)
    async def admin_ok(update, ctx, require_bot_admin=False):
        calls.append(require_bot_admin)
        return True
    monkeypatch.setattr(bot, "group_state", fake_state)
    monkeypatch.setattr(bot, "group_admin", admin_ok)
    chat = SimpleNamespace(id=-100123, type="supergroup")
    actor = SimpleNamespace(id=1, first_name="Admin")

    clear = FakeMessage("/setrules")
    update = SimpleNamespace(effective_message=clear, effective_chat=chat, effective_user=actor)
    asyncio.run(bot.group_tools(update, SimpleNamespace(args=[], bot=SimpleNamespace(id=999))))
    assert state["rules"] == ""

    lock = FakeMessage("/lock links")
    update = SimpleNamespace(effective_message=lock, effective_chat=chat, effective_user=actor)
    class AdminBot:
        id = 999
        async def get_chat_member(self, chat_id, user_id):
            return SimpleNamespace(can_delete_messages=True)
    asyncio.run(bot.group_tools(update, SimpleNamespace(args=["links"], bot=AdminBot())))
    assert state["lock_links"] == "1"
    assert calls[-1] is True


def test_link_lock_deletes_member_links_but_exempts_group_admins(monkeypatch):
    state = {"lock_links": "1", "blacklist": "[]", "filters": "{}"}
    monkeypatch.setattr(bot, "group_state", lambda chat_id, key, value=None, write=False: state.get(key))
    monkeypatch.setattr(bot, "conn", lambda: FakeConnection())

    class FakeBot:
        id = 999
        def __init__(self, status):
            self.status = status
        async def get_chat_member(self, chat_id, user_id):
            return SimpleNamespace(status=self.status)

    chat = SimpleNamespace(id=-100123, type="supergroup")
    member = SimpleNamespace(id=101, first_name="Member", full_name="Member")
    member_message = FakeMessage("Check https://example.com")
    member_update = SimpleNamespace(effective_message=member_message, effective_chat=chat, effective_user=member)
    asyncio.run(bot.group_text_tools(member_update, SimpleNamespace(bot=FakeBot("member"))))
    assert member_message.deleted is True

    admin_message = FakeMessage("Admin link https://example.com")
    admin_update = SimpleNamespace(effective_message=admin_message, effective_chat=chat, effective_user=member)
    asyncio.run(bot.group_text_tools(admin_update, SimpleNamespace(bot=FakeBot("administrator"))))
    assert admin_message.deleted is False


def test_link_lock_detects_telegram_hidden_text_links(monkeypatch):
    state = {"lock_links": "1", "blacklist": "[]", "filters": "{}"}
    monkeypatch.setattr(bot, "group_state", lambda chat_id, key, value=None, write=False: state.get(key))
    monkeypatch.setattr(bot, "conn", lambda: FakeConnection())

    class FakeBot:
        id = 999
        async def get_chat_member(self, chat_id, user_id):
            return SimpleNamespace(status="member")

    chat = SimpleNamespace(id=-100123, type="supergroup")
    actor = SimpleNamespace(id=101, first_name="Member", full_name="Member")
    message = FakeMessage("tap here")
    message.entities = [SimpleNamespace(type="text_link", url="https://example.com")]
    update = SimpleNamespace(effective_message=message, effective_chat=chat, effective_user=actor)
    asyncio.run(bot.group_text_tools(update, SimpleNamespace(bot=FakeBot())))
    assert message.deleted is True



def test_scramble_game_persists_round_and_awards_first_correct_answer(monkeypatch):
    state = {}
    awards = []
    def fake_state(chat_id, key, value=None, write=False):
        if write:
            state[key] = value
        return state.get(key)
    monkeypatch.setattr(bot, "group_state", fake_state)
    monkeypatch.setattr(bot.random, "choice", lambda values: "planet")
    monkeypatch.setattr(bot.random, "shuffle", lambda letters: letters.reverse())
    async def award(chat, actor, amount):
        awards.append((chat.id, actor.id, amount))
    monkeypatch.setattr(bot, "_award_chat_game_coins", award)
    chat = SimpleNamespace(id=-100123, type="supergroup")
    actor = SimpleNamespace(id=101, first_name="Winner")
    start = FakeMessage("/scramble")
    update = SimpleNamespace(effective_message=start, effective_chat=chat, effective_user=actor)
    asyncio.run(bot.chat_game_command(update, SimpleNamespace(args=[])))
    assert '"type": "scramble"' in state["chat_game"]
    assert "PLANET" not in start.sent[0][0]

    answer = FakeMessage("planet")
    answer_update = SimpleNamespace(effective_message=answer, effective_chat=chat, effective_user=actor)
    try:
        asyncio.run(bot.chat_game_text(answer_update, SimpleNamespace()))
    except bot.ApplicationHandlerStop:
        pass
    else:
        raise AssertionError("A correct answer must stop later text handlers")
    assert state["chat_game"] == ""
    assert awards == [(-100123, 101, 30)]
    assert "30 coins" in answer.sent[0][0]


def test_wrong_scramble_guess_does_not_end_round_or_block_other_messages(monkeypatch):
    state = {"chat_game": '{"type":"scramble","word":"planet","scrambled":"tenalp"}'}
    monkeypatch.setattr(bot, "group_state", lambda chat_id, key, value=None, write=False: state.get(key))
    msg = FakeMessage("hello")
    update = SimpleNamespace(effective_message=msg, effective_chat=SimpleNamespace(id=-100123, type="supergroup"), effective_user=SimpleNamespace(id=1, first_name="A"))
    assert asyncio.run(bot.chat_game_text(update, SimpleNamespace())) is None
    assert state["chat_game"].startswith('{"type":"scramble"')
    assert not msg.sent


def test_guess_game_gives_higher_lower_and_awards_exact_answer(monkeypatch):
    state = {}
    awards = []
    def fake_state(chat_id, key, value=None, write=False):
        if write:
            state[key] = value
        return state.get(key)
    monkeypatch.setattr(bot, "group_state", fake_state)
    monkeypatch.setattr(bot.random, "randint", lambda low, high: 42)
    async def award(chat, actor, amount):
        awards.append(amount)
    monkeypatch.setattr(bot, "_award_chat_game_coins", award)
    chat = SimpleNamespace(id=-100123, type="supergroup")
    actor = SimpleNamespace(id=5, first_name="Player")
    start = FakeMessage("/guess")
    asyncio.run(bot.chat_game_command(SimpleNamespace(effective_message=start, effective_chat=chat, effective_user=actor), SimpleNamespace(args=[])))
    low = FakeMessage("30")
    try:
        asyncio.run(bot.chat_game_text(SimpleNamespace(effective_message=low, effective_chat=chat, effective_user=actor), SimpleNamespace()))
    except bot.ApplicationHandlerStop:
        pass
    assert "Higher" in low.sent[0][0]
    win = FakeMessage("42")
    try:
        asyncio.run(bot.chat_game_text(SimpleNamespace(effective_message=win, effective_chat=chat, effective_user=actor), SimpleNamespace()))
    except bot.ApplicationHandlerStop:
        pass
    assert state["chat_game"] == ""
    assert awards == [30]
    assert "won +30 coins" in win.sent[0][0]


def test_wordchain_rejects_same_player_and_accepts_next_player(monkeypatch):
    state = {"chat_game": '{"type":"wordchain","last_word":"apple","last_user":1,"used":["apple"]}'}
    awards = []
    monkeypatch.setattr(bot, "group_state", lambda chat_id, key, value=None, write=False: state.__setitem__(key, value) if write else state.get(key))
    async def award(chat, actor, amount):
        awards.append((actor.id, amount))
    monkeypatch.setattr(bot, "_award_chat_game_coins", award)
    chat = SimpleNamespace(id=-100123, type="supergroup")
    same = FakeMessage("enter")
    same_update = SimpleNamespace(effective_message=same, effective_chat=chat, effective_user=SimpleNamespace(id=1, first_name="One"))
    try:
        asyncio.run(bot.chat_game_text(same_update, SimpleNamespace()))
    except bot.ApplicationHandlerStop:
        pass
    assert "Ek turn" in same.sent[0][0]
    assert not awards

    next_msg = FakeMessage("enter")
    next_update = SimpleNamespace(effective_message=next_msg, effective_chat=chat, effective_user=SimpleNamespace(id=2, first_name="Two"))
    try:
        asyncio.run(bot.chat_game_text(next_update, SimpleNamespace()))
    except bot.ApplicationHandlerStop:
        pass
    assert '"last_word": "enter"' in state["chat_game"]
    assert awards == [(2, 5)]


def test_setrules_without_text_clears_rules_and_link_lock_toggles(monkeypatch):
    state = {"rules": "Old rules"}
    async def admin_ok(*args, **kwargs):
        return True
    monkeypatch.setattr(bot, "group_admin", admin_ok)
    monkeypatch.setattr(bot, "group_state", lambda chat_id, key, value=None, write=False: state.__setitem__(key, value) if write else state.get(key))
    chat = SimpleNamespace(id=-100123, type="supergroup")
    actor = SimpleNamespace(id=1, first_name="Admin")
    clear_msg = FakeMessage("/setrules")
    asyncio.run(bot.group_tools(SimpleNamespace(effective_message=clear_msg, effective_chat=chat, effective_user=actor), SimpleNamespace(args=[])))
    assert state["rules"] == ""

    lock_msg = FakeMessage("/lock links")
    asyncio.run(bot.group_tools(SimpleNamespace(effective_message=lock_msg, effective_chat=chat, effective_user=actor), SimpleNamespace(args=["links"])))
    assert state["lock_links"] == "1"
    unlock_msg = FakeMessage("/unlock links")
    asyncio.run(bot.group_tools(SimpleNamespace(effective_message=unlock_msg, effective_chat=chat, effective_user=actor), SimpleNamespace(args=["links"])))
    assert state["lock_links"] == "0"


def test_help_and_group_commands_include_new_chat_features(monkeypatch):
    monkeypatch.setattr(bot, "touch", lambda _user: None)
    msg = FakeMessage("/help")
    update = SimpleNamespace(effective_message=msg, effective_user=SimpleNamespace(id=1, first_name="Member"))
    asyncio.run(bot.help_cmd(update, SimpleNamespace()))
    guide = msg.sent[0][0]
    assert all(command in guide for command in ("/scramble", "/guess", "/wordchain", "/stopgame", "/lock links", "/unlock links"))
