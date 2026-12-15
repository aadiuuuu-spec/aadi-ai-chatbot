"""Regression tests for Unicode name rendering in SAM's bitmap cards."""

import bot
import ui.render as renderer


class FakeMask:
    def __init__(self, payload):
        self.payload = payload
        self.size = (len(payload), 1)

    def __bytes__(self):
        return self.payload


class FakeFont:
    def getmask(self, value):
        if value in {"\U0010FFFF", "\u0378", "\uFFFF", "ꜱ", "ᴀ", "ᴍ", "ꪜ"}:
            return FakeMask(b"missing-glyph")
        return FakeMask(value.encode("utf-8"))

    def getlength(self, value):
        return len(value) * 10


def test_couple_name_fallback_uses_real_missing_glyph_sentinel():
    rendered = bot._couple_visual_name("ꜱ ᴀ ᴍ ꪜ", FakeFont(), 200)
    assert rendered == "S A M"
    assert "ꪜ" not in rendered


def test_quote_name_fallback_maps_unsupported_latin_small_caps():
    font = FakeFont()
    assert renderer._font_has_glyph(font, "ꜱ") is False
    assert renderer._font_safe_cluster("ꜱ", font) == "S"


def test_quote_glyph_check_rejects_a_missing_script_glyph():
    assert renderer._font_has_glyph(FakeFont(), "ꪜ") is False


def test_qr_generates_quote_for_anonymous_group_admin(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    import sticker_studio

    async def fake_make(context, replied, **kwargs):
        assert replied.text == "quoted text"
        return b"generated-sticker"

    monkeypatch.setattr(sticker_studio, "_make_quote_sticker", fake_make)

    class Message:
        reply_to_message = SimpleNamespace(message_id=10, text="quoted text")
        chat_id = -100123
        message_id = 11

        async def reply_sticker(self, data, **kwargs):
            self.sent = data

        async def reply_text(self, text, **kwargs):
            self.error = text

    message = Message()
    update = SimpleNamespace(
        effective_message=message,
        effective_user=None,
        update_id=12345,
    )
    asyncio.run(sticker_studio.qr_command(update, SimpleNamespace(args=[])))
    assert message.sent == b"generated-sticker"
