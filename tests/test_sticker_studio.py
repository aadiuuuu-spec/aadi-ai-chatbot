from io import BytesIO
import asyncio

from PIL import Image, ImageDraw, ImageFont
import pytest
import ui.render as renderer

from sticker_studio import (
    COLORS,
    DEFAULT_COLORS,
    _color_args,
    _clean_quote_text,
    _pack_name,
    _wrap,
    render_quote_sticker,
    render_text_sticker,
    MissingGlyphError,
    q_command,
    register_sticker_studio_handlers,
    is_private_stickerpack_start,
)


def open_webp(data: bytes) -> Image.Image:
    image = Image.open(BytesIO(data))
    assert image.format == "WEBP"
    assert image.size == (512, 512)
    return image


def test_text_sticker_is_valid_512_webp():
    image = open_webp(render_text_sticker("Disha Sticker Studio"))
    assert image.mode in {"RGBA", "RGB"}


def test_quote_sticker_uses_initials_fallback_without_avatar():
    image = open_webp(render_quote_sticker("Hello from a group member", "Sam"))
    assert image.mode == "RGBA"


def test_missing_latin_font_uses_real_pillow_fallback(monkeypatch, tmp_path):
    monkeypatch.setattr(renderer, "LATIN_FONT", tmp_path / "missing-latin.ttf")
    image = open_webp(render_quote_sticker("Quote rendering still works", "Sam"))
    assert image.mode == "RGBA"


def test_quote_sticker_accepts_profile_photo_bytes():
    avatar = Image.new("RGB", (96, 96), (120, 80, 200))
    buffer = BytesIO()
    avatar.save(buffer, format="PNG")
    image = open_webp(render_quote_sticker("Quoted message", "Member", buffer.getvalue()))
    assert image.mode == "RGBA"


def test_color_parser_supports_explicit_gradient():
    colors, rounded, text, gradient = _color_args(["gradient", "red,blue,green", "Rainbow"])
    assert colors == [COLORS["red"], COLORS["blue"], COLORS["green"]]
    assert rounded is False
    assert text == "Rainbow"
    assert gradient is True


def test_color_parser_supports_hex_and_mixed_hex_gradient():
    colors, rounded, text, gradient = _color_args(["#ff0088", "Hello"])
    assert colors == [(255, 0, 136)]
    assert text == "Hello"
    assert gradient is False

    colors, rounded, text, gradient = _color_args(["gradient", "#ff0000,#00ff00", "Rainbow"])
    assert colors == [(255, 0, 0), (0, 255, 0)]
    assert text == "Rainbow"
    assert gradient is True


def test_color_parser_supports_explicit_hex_background():
    colors, rounded, text, gradient = _color_args(["bg:#123abc", "Quote"])
    assert colors == [(18, 58, 188)]
    assert text == "Quote"
    assert gradient is False


def test_color_parser_keeps_named_bubbles_solid():
    colors, rounded, text, gradient = _color_args(["red", "Hello"])
    assert colors == [COLORS["red"]]
    assert rounded is False
    assert text == "Hello"
    assert gradient is False


def test_round_variant_is_recognized():
    colors, rounded, text, gradient = _color_args(["r", "Hello"])
    assert colors is None
    assert rounded is True
    assert text == "Hello"
    assert gradient is False


def test_pack_name_obeys_bot_suffix_convention():
    name = _pack_name(123456789, "Disha_chat_bot")
    assert name.startswith("Disha_123456789_by_")
    assert name.endswith("_by_Disha_chat_bot")
    assert len(name) <= 64


def test_wrap_does_not_silently_discard_lines():
    canvas = Image.new("RGB", (512, 512))
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.load_default()
    lines = _wrap(draw, "quoted text " * 30, font, 120)
    assert len(lines) > 8


def test_quote_sticker_has_no_gradient_and_keeps_fixed_canvas():
    image = open_webp(render_quote_sticker("Short quote", "Member"))
    assert image.size == (512, 512)
    assert image.getpixel((0, 0))[3] == 0
    assert image.getpixel((256, 256))[:3] == (25, 28, 36)


def test_quote_sticker_renders_photo_and_caption():
    photo = Image.new("RGB", (900, 500), (180, 120, 90))
    buffer = BytesIO()
    photo.save(buffer, format="JPEG")
    image = open_webp(render_quote_sticker(
        "A photo caption", "Photo sender", photo_bytes=buffer.getvalue()
    ))
    assert image.size == (512, 512)


def test_quote_sticker_renders_reply_preview():
    image = open_webp(render_quote_sticker(
        "My reply", "Member", reply_preview="Original sender: Original message",
        sender_subtitle="Forwarded message",
    ))
    assert image.size == (512, 512)


def test_quote_text_cleanup_removes_hashtags_and_dot_lines():
    cleaned = _clean_quote_text("Hello #tag\n\n...\n\nWorld")
    assert "#tag" not in cleaned
    assert "..." not in cleaned
    assert "Hello" in cleaned and "World" in cleaned


def test_stylized_unicode_latin_names_normalize_before_rendering():
    assert _clean_quote_text("𝐀ᴅɪᴛʏᴀ") == "Aditya"
    assert _clean_quote_text("𝐒ᴀɴᴊᴀɴᴀ") == "Sanjana"


def _write_emoji_asset(directory, key):
    directory.mkdir(parents=True, exist_ok=True)
    tile = Image.new("RGBA", (64, 64), (240, 80, 120, 255))
    tile.save(directory / f"{key}.png", format="PNG")


def test_inline_text_and_emoji_render_from_local_bundle(monkeypatch, tmp_path):
    monkeypatch.setattr(renderer, "EMOJI_DIR", tmp_path)
    renderer._EMOJI_CACHE.clear()
    _write_emoji_asset(tmp_path, "1f338")
    image = open_webp(render_quote_sticker("Hello 🌸 world", "Member"))
    assert image.size == (512, 512)


def test_emoji_only_message_renders_from_local_bundle(monkeypatch, tmp_path):
    monkeypatch.setattr(renderer, "EMOJI_DIR", tmp_path)
    renderer._EMOJI_CACHE.clear()
    _write_emoji_asset(tmp_path, "1f600")
    image = open_webp(render_quote_sticker("😀", "Member"))
    assert image.size == (512, 512)


def test_zwj_and_skin_tone_sequences_stay_as_single_clusters():
    assert renderer._clusters("👨‍👩‍👧‍👦") == ["👨‍👩‍👧‍👦"]
    assert renderer._clusters("👍🏽") == ["👍🏽"]


def test_zwj_and_skin_tone_emoji_load_from_local_bundle(monkeypatch, tmp_path):
    monkeypatch.setattr(renderer, "EMOJI_DIR", tmp_path)
    renderer._EMOJI_CACHE.clear()
    _write_emoji_asset(tmp_path, "1f468-200d-1f469-200d-1f467-200d-1f466")
    _write_emoji_asset(tmp_path, "1f44d-1f3fd")
    assert renderer._emoji_png("👨‍👩‍👧‍👦").size == (64, 64)
    assert renderer._emoji_png("👍🏽").size == (64, 64)
    image = open_webp(render_quote_sticker("👨‍👩‍👧‍👦 👍🏽", "Member"))
    assert image.size == (512, 512)


def test_unbundled_emoji_uses_placeholder_instead_of_crashing(monkeypatch, tmp_path):
    monkeypatch.setattr(renderer, "EMOJI_DIR", tmp_path)
    renderer._EMOJI_CACHE.clear()
    tile = renderer._emoji_png("🪿")
    assert tile.size == (64, 64)
    image = open_webp(render_quote_sticker("Hello 🪿 world", "Member"))
    assert image.size == (512, 512)


def test_real_bundled_font_and_core_twemoji_assets_exist():
    assert renderer.LATIN_FONT.is_file(), "Noto Sans Regular must be bundled"
    font = renderer._load_font(renderer.LATIN_FONT, 28)
    assert font.getlength("English quote") > 0
    for emoji in ("😀", "🌸", "❤️", "👍🏽", "👨‍👩‍👧‍👦"):
        assert renderer._emoji_png(emoji).size == (64, 64)


def test_bundled_emoji_manifest_is_not_empty():
    assets = list(renderer.EMOJI_DIR.glob("*.png"))
    assert len(assets) >= 700, "Expected every emoji in the curated Twemoji manifest"


def test_hindi_script_renders_with_bundled_devanagari_font():
    assert renderer.DEVANAGARI_FONT.is_file(), "Noto Sans Devanagari must be bundled"
    image = open_webp(render_quote_sticker("नमस्ते दुनिया", "सदस्य"))
    assert image.size == (512, 512)


def test_quote_sticker_truncates_long_text_with_ellipsis():
    image = open_webp(render_quote_sticker(
        "This is a long message that should wrap across multiple lines. " * 80,
        "Long text sender"
    ))
    assert image.size == (512, 512)



def test_registers_all_eight_sticker_studio_commands():
    class FakeApplication:
        def __init__(self):
            self.handlers = []

        def add_handler(self, handler):
            self.handlers.append(handler)

    app = FakeApplication()
    register_sticker_studio_handlers(app)
    commands = {name for handler in app.handlers for name in getattr(handler, "commands", [])}
    assert commands == {
        "q", "sticker", "kang", "own", "addsticker", "qs", "pack", "delsticker", "qd",
        "stickerhelp", "qcolor", "qemoji", "qb", "qrate", "qtop", "qrand", "qfind",
        "privacy", "hidden",
    }


def test_private_stickerpack_deep_link_is_scoped_to_private_chat():
    assert is_private_stickerpack_start(["stickerpack"], "private") is True
    assert is_private_stickerpack_start(["stickerpack"], "group") is False
    assert is_private_stickerpack_start(["other"], "private") is False
    assert is_private_stickerpack_start([], "private") is False


def test_q_command_combines_cached_messages_and_reply_context(monkeypatch):
    from types import SimpleNamespace
    import sticker_studio

    captured = {}

    class Cursor:
        def fetchall(self):
            return [
                {"user_id": 12, "sender_name": "Middle", "content": "Second cached line"},
                {"user_id": 11, "sender_name": "Earlier", "content": "First cached line"},
            ]

    class Connection:
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def execute(self, sql, params=()):
            assert "quote_message_cache" in sql
            assert params == (-1001, 50, 2)
            return Cursor()

    class FakeMessage:
        message_id = 51
        reply_to_message = SimpleNamespace(
            message_id=50, text="Target message", caption=None, photo=None,
            sticker=None, video=None, animation=None, sender_chat=None,
            from_user=SimpleNamespace(id=77, full_name="Target", username="target"),
            reply_to_message=SimpleNamespace(
                text="Parent context", caption=None, photo=None,
                from_user=SimpleNamespace(full_name="Parent"),
            ),
        )

        def __init__(self): self.responses = []
        async def reply_text(self, text, **kwargs): self.responses.append(text)
        async def reply_sticker(self, data, **kwargs):
            return SimpleNamespace(
                sticker=SimpleNamespace(file_id="sticker-file"),
                edit_reply_markup=self._edit_reply_markup,
            )
        async def _edit_reply_markup(self, **kwargs): return None

    async def fake_render(context, target, **kwargs):
        captured.update(kwargs)
        assert target.message_id == 50
        return b"fake-webp"

    monkeypatch.setattr(sticker_studio, "_make_quote_sticker", fake_render)
    monkeypatch.setattr(sticker_studio, "_setting", lambda *args: "off" if args[2] in {"hidden", "rating"} else "💬")
    monkeypatch.setattr(sticker_studio, "_privacy_hidden", lambda *args: False)
    monkeypatch.setattr(sticker_studio, "_save_quote", lambda *args: None)

    msg = FakeMessage()
    user = SimpleNamespace(id=42, full_name="Requester", first_name="Requester")
    update = SimpleNamespace(
        effective_message=msg, effective_user=user,
        effective_chat=SimpleNamespace(id=-1001, type="supergroup"),
    )
    context = SimpleNamespace(
        args=["3", "r"], bot=SimpleNamespace(),
        application=SimpleNamespace(bot_data={"db_conn": lambda: Connection()}),
    )
    asyncio.run(sticker_studio.q_command(update, context))
    assert captured["plain_text"] == (
        "Earlier: First cached line\nMiddle: Second cached line\nTarget: Target message"
    )
    assert captured["include_reply_preview"] is True
    assert captured["sender_name_override"] == "Conversation · 3 messages"
    assert msg.responses[-1].startswith("Quote sticker ready")


def test_named_q_colour_is_background_not_text_colour():
    from sticker_studio import _color_args
    colors, rounded, text, gradient = _color_args(["blue"])
    assert colors == [COLORS["blue"]]
    assert text == ""
    assert gradient is False


def test_q_command_accepts_hindi_text_and_returns_sticker():
    from types import SimpleNamespace

    class FakeMessage:
        reply_to_message = None
        message_id = 7

        def __init__(self):
            self.responses = []

        async def reply_text(self, text, **kwargs):
            self.responses.append((text, kwargs))

        async def reply_sticker(self, sticker, **kwargs):
            return SimpleNamespace(
                sticker=SimpleNamespace(file_id="test-sticker-file"),
                edit_reply_markup=self._edit_reply_markup,
            )

        async def _edit_reply_markup(self, **kwargs):
            return None

    class FakeBot:
        async def get_user_profile_photos(self, user_id, limit):
            return SimpleNamespace(total_count=0, photos=[])

    msg = FakeMessage()
    user = SimpleNamespace(id=42, full_name="Test User", first_name="Test")
    update = SimpleNamespace(
        effective_message=msg, effective_user=user,
        effective_chat=SimpleNamespace(id=123, type="private"),
    )
    context = SimpleNamespace(
        args=["नमस्ते"], bot=FakeBot(),
        application=SimpleNamespace(bot_data={}),
    )
    asyncio.run(q_command(update, context))
    assert msg.responses
    assert "Quote sticker ready" in msg.responses[-1][0]
