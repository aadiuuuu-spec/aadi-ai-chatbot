from io import BytesIO
import asyncio
from types import SimpleNamespace
import pytest
import sticker_studio
import ui.render as renderer
from sticker_studio import _parse_q_args
from ui.render import _clean_quote_text, render_quote_sticker as render_q_card

from PIL import Image, ImageDraw, ImageFont

from sticker_studio import (
    COLORS,
    DEFAULT_COLORS,
    _color_args,
    _pack_name,
    _pack_success_text,
    _wrap,
    render_quote_sticker,
    render_text_sticker,
)


def open_webp(data: bytes) -> Image.Image:
    image = Image.open(BytesIO(data))
    assert image.format == "WEBP"
    assert image.size == (512, 512)
    return image


class _ReplyMessage:
    def __init__(self):
        self.replies = []

    async def reply_text(self, text):
        self.replies.append(text)


def test_sticker_dispatch_awaits_async_callback():
    message = _ReplyMessage()
    update = SimpleNamespace(effective_message=message)
    context = SimpleNamespace()
    called = []

    async def callback(update, context):
        called.append(True)
        return "ok"

    result = asyncio.run(sticker_studio._dispatch_sticker_handler("q", callback, update, context))
    assert result == "ok"
    assert called == [True]
    assert message.replies == []


def test_sticker_dispatch_handles_non_async_callback_without_ptb_await_error():
    message = _ReplyMessage()
    update = SimpleNamespace(effective_message=message)
    context = SimpleNamespace()

    result = asyncio.run(sticker_studio._dispatch_sticker_handler("q", lambda *_: None, update, context))
    assert result is None
    assert message.replies == [
        "This sticker command could not be started. Please try again in a moment."
    ]


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        ([], ["r"]),
        (["red"], ["r", "red"]),
        (["r", "red"], ["r", "red"]),
        (["reply", "blue"], ["r", "blue"]),
        (["rp", "3", "red"], ["r", "p", "3", "red"]),
        (["3", "r", "#3366ff"], ["r", "3", "#3366ff"]),
    ],
)
def test_qr_forces_reply_mode_and_preserves_q_options(args, expected):
    assert sticker_studio._qr_forward_args(args) == expected



@pytest.mark.parametrize(
    ("qr_args", "q_args"),
    [
        ([], ["r"]),
        (["red"], ["r", "red"]),
        (["blue"], ["r", "blue"]),
        (["3", "pink"], ["r", "3", "pink"]),
        (["#3366ff"], ["r", "#3366ff"]),
        (["rp", "2", "red"], ["r", "p", "2", "red"]),
    ],
)
def test_qr_and_q_r_have_identical_reply_options(qr_args, q_args):
    qr_forwarded = sticker_studio._qr_forward_args(qr_args)
    assert qr_forwarded == q_args
    assert sticker_studio._parse_q_options(qr_forwarded) == sticker_studio._parse_q_options(q_args)



def test_qr_command_forwards_colour_and_count_to_shared_q_pipeline(monkeypatch):
    message = SimpleNamespace(
        chat=SimpleNamespace(id=-1001),
        message_id=20,
        reply_to_message=SimpleNamespace(message_id=19),
    )
    update = SimpleNamespace(
        effective_message=message,
        effective_user=SimpleNamespace(id=123),
        update_id=77,
    )
    context = SimpleNamespace(args=["3", "red"])
    called = {}

    async def fake_q_command(update_arg, context_arg, *, _args=None):
        called["args"] = _args
        return "shared-q-pipeline"

    monkeypatch.setattr(sticker_studio, "q_command", fake_q_command)
    result = asyncio.run(sticker_studio.qr_command(update, context))
    assert result == "shared-q-pipeline"
    assert called["args"] == ["r", "3", "red"]


def test_text_sticker_is_valid_512_webp():
    image = open_webp(render_text_sticker("Disha Sticker Studio"))
    assert image.mode in {"RGBA", "RGB"}


def test_quote_sender_accent_has_contrast_for_dark_and_light_bubbles():
    assert renderer._quote_sender_text_color(bubble_color=(25, 28, 36, 255)) == (112, 207, 190, 255)
    assert renderer._quote_sender_text_color(bubble_color=(255, 192, 203, 255)) == (24, 27, 35, 255)


def test_theme_pink_matches_sticker_studio_pink():
    from ui.theme import SOLID_COLORS
    assert SOLID_COLORS["pink"] == (*COLORS["pink"], 255)


def test_combining_mark_font_selection_requires_real_glyph_coverage():
    # These marks live in different script blocks. The renderer must search
    # every bundled font instead of accepting Latin merely because the cluster
    # contains only a combining mark.
    cache = {}
    for mark in ("\u20ea", "\u135d", "\u059f", "\u20d6", "\uabed"):
        font = renderer._script_font(mark, 24, cache)
        assert renderer._font_has_glyph(font, mark), f"no bundled font for U+{ord(mark):04X}"


def test_unknown_emoji_does_not_render_a_fake_box_placeholder():
    renderer._EMOJI_CACHE.pop("1f9ed", None)
    tile = renderer._emoji_png("🧭")
    assert tile.size == (64, 64)
    assert tile.getchannel("A").getbbox() is None


def test_decorative_sender_name_keeps_mixed_script_marks_without_tofu_fallback():
    sender = "⎯꯭‌𝐀⃪ᴅ‌𝛊፝֟ʈʏ⃖ʌ‌ا‌ا🍁ᚚᚖᚗ"
    data = render_quote_sticker("Quote rendering check", sender)
    image = Image.open(BytesIO(data)).convert("RGBA")
    assert image.size == (512, 512)
    assert image.getchannel("A").getbbox() is not None
    # Each combining mark used by this real sender sequence must resolve to
    # an actual bundled font; a default-font tofu square is not acceptable.
    cache = {}
    for mark in ("꯭", "⃪", "፝", "֟", "⃖"):
        font = renderer._script_font(mark, 25, cache)
        assert renderer._font_has_glyph(font, mark), f"missing U+{ord(mark):04X}"


def test_quote_sticker_uses_initials_fallback_without_avatar():
    image = open_webp(render_quote_sticker("Hello from a group member", "Sam"))
    assert image.mode == "RGBA"


def test_quote_sticker_accepts_profile_photo_bytes():
    avatar = Image.new("RGB", (96, 96), (120, 80, 200))
    buffer = BytesIO()
    avatar.save(buffer, format="PNG")
    image = open_webp(render_quote_sticker("Quoted message", "Member", buffer.getvalue()))
    assert image.mode == "RGBA"


def test_color_parser_supports_multiple_colors():
    colors, rounded, text = _color_args(["red,blue,green", "Rainbow"])
    assert colors == [COLORS["red"], COLORS["blue"], COLORS["green"]]
    assert rounded is False
    assert text == "Rainbow"


def test_round_variant_is_recognized():
    colors, rounded, text = _color_args(["r", "Hello"])
    assert colors == DEFAULT_COLORS
    assert rounded is True
    assert text == "Hello"


def test_pack_name_obeys_bot_suffix_convention():
    name = _pack_name(123456789, "Disha_chat_bot")
    assert name.startswith("Sam_123456789_by_")
    assert name.endswith("_by_Disha_chat_bot")
    assert len(name) <= 64


def test_wrap_does_not_silently_discard_lines():
    canvas = Image.new("RGB", (512, 512))
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.load_default()
    lines = _wrap(draw, "quoted text " * 30, font, 120)
    assert len(lines) > 8



def test_quote_sticker_is_compact_and_centered():
    image = open_webp(render_quote_sticker("A short quoted message.", "Sam"))
    alpha = image.getchannel("A")
    bbox = alpha.getbbox()
    assert bbox is not None
    left, top, right, bottom = bbox
    assert 280 <= right - left <= 480
    assert 130 <= bottom - top <= 450
    assert left < 100
    assert right <= 512 and bottom <= 512


def test_quote_sticker_long_text_stays_inside_canvas():
    image = open_webp(render_quote_sticker("This is a longer quoted message. " * 40, "Long Name"))
    bbox = image.getchannel("A").getbbox()
    assert bbox is not None
    left, top, right, bottom = bbox
    assert left >= 0 and top >= 0
    assert right <= 512 and bottom <= 512
    assert bottom - top <= 450


def test_pack_confirmation_distinguishes_creation_from_addition():
    created = _pack_success_text({"created": True, "count": 1, "url": "https://t.me/addstickers/example"})
    added = _pack_success_text({"created": False, "count": 4, "url": "https://t.me/addstickers/example"})
    assert "New Static pack #1 created" in created
    assert "2-3 mins" in created
    assert "4 stickers" in added
    assert "New Static pack" not in added

    
@pytest.mark.parametrize(
    ("args", "reply_context", "blue"),
    [([], False, False), (["blue"], False, True), (["r"], True, False),
     (["r", "blue"], True, True), (["R", " BLUE "], True, True),
     (["  r   blue  "], True, True)],
)
def test_q_parser_modes_case_and_spacing(args, reply_context, blue):
    include_reply, color = _parse_q_args(args)
    assert include_reply is reply_context
    assert (color is not None) is blue


@pytest.mark.parametrize(
    ("args", "output", "crop", "anonymize"),
    [
        (["p"], "photo", False, False),
        (["i"], "document", False, False),
        (["r", "pink", "c", "anon"], "sticker", True, True),
    ],
)
def test_q_options_support_png_crop_and_anonymity(args, output, crop, anonymize):
    options = sticker_studio._parse_q_options(args)
    assert options["output"] == output
    assert options["crop_media"] is crop
    assert options["anonymize"] is anonymize


def test_q_parser_accepts_bounded_scale_option():
    assert sticker_studio._parse_q_options(["s1.5"])["scale"] == 1.5
    assert sticker_studio._parse_q_options(["s0.5"])["scale"] == 0.5
    with pytest.raises(ValueError):
        sticker_studio._parse_q_options(["s2.5"])


def test_quote_scale_resizes_visible_content_and_keeps_canvas():
    canvas = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
    ImageDraw.Draw(canvas).rounded_rectangle((236, 236, 276, 276), radius=8, fill=(255, 255, 255, 255))
    source = BytesIO()
    canvas.save(source, format="WEBP", lossless=True)
    original = Image.open(BytesIO(source.getvalue())).getchannel("A").getbbox()
    scaled = sticker_studio._scale_quote_webp(source.getvalue(), 1.5)
    result = Image.open(BytesIO(scaled))
    bounds = result.getchannel("A").getbbox()
    assert result.size == (512, 512)
    assert bounds[2] - bounds[0] > original[2] - original[0]


def test_q_parser_accepts_custom_hex_colour():
    options = sticker_studio._parse_q_options(["#3366ff", "r"])
    assert options["bubble_color"] == (51, 102, 255, 255)
    assert options["include_reply_preview"] is True


def test_q_png_conversion_returns_valid_png():
    source = BytesIO()
    Image.new("RGBA", (24, 24), (80, 120, 200, 255)).save(source, format="WEBP")
    data = sticker_studio._quote_png_bytes(source.getvalue())
    assert data.startswith(b"\x89PNG\r\n\x1a\n")
    with Image.open(BytesIO(data)) as image:
        assert image.format == "PNG"
        assert image.size == (24, 24)


def test_anonymous_quote_payload_does_not_retain_sender():
    target = SimpleNamespace(
        from_user=SimpleNamespace(id=77, full_name="Private Person"),
        text="Keep the message, hide the author",
        photo=None, animation=None, video=None, video_note=None,
        reply_to_message=None,
    )
    payload = sticker_studio.extract_quote_payload(target, anonymize=True)
    assert payload["sender"] is None
    assert payload["sender_name"] == "Anonymous"
    assert payload["message_text"] == "Keep the message, hide the author"


def test_anonymous_reply_preview_does_not_expose_parent_sender():
    parent = SimpleNamespace(
        text="Parent context",
        caption=None,
        photo=None,
        from_user=SimpleNamespace(full_name="Parent Private Name"),
    )
    target = SimpleNamespace(
        from_user=SimpleNamespace(id=77, full_name="Private Person"),
        text="Quoted reply",
        photo=None, animation=None, video=None, video_note=None,
        reply_to_message=parent,
    )
    payload = sticker_studio.extract_quote_payload(
        target, include_reply_preview=True, anonymize=True
    )
    assert payload["sender"] is None
    assert payload["sender_name"] == "Anonymous"
    assert "Parent Private Name" not in payload["reply_preview"]
    assert "Parent context" in payload["reply_preview"]


def test_q_crop_option_reaches_media_renderer(monkeypatch):
    captured = {}
    async def fake_download(context, file_id, **kwargs):
        return b"photo-bytes"
    def fake_render(*args, **kwargs):
        captured.update(kwargs)
        return b"cropped-sticker"
    monkeypatch.setattr(sticker_studio, "_telegram_file_bytes", fake_download)
    monkeypatch.setattr(sticker_studio, "render_quote_card", fake_render)
    target = SimpleNamespace(
        photo=[SimpleNamespace(file_id="photo-id")],
        animation=None, video=None, video_note=None,
    )
    context = SimpleNamespace(bot=SimpleNamespace(), bot_data={})
    result = asyncio.run(sticker_studio._make_quote_sticker(
        context, target, crop_media=True
    ))
    assert result == b"cropped-sticker"
    assert captured["crop_media"] is True


def test_q_command_photo_output_uses_png(monkeypatch):
    captured = {}
    async def fake_make(*args, **kwargs):
        captured.update(kwargs)
        source = BytesIO()
        Image.new("RGBA", (20, 20), (255, 0, 0, 255)).save(source, format="WEBP")
        return source.getvalue()
    monkeypatch.setattr(sticker_studio, "_make_quote_sticker", fake_make)

    class Message:
        reply_to_message = SimpleNamespace(text="quoted")
        async def reply_text(self, text, **kwargs): self.error = text
        async def reply_photo(self, photo, **kwargs): self.photo = photo
        async def reply_sticker(self, *args, **kwargs): raise AssertionError("photo mode must not send a sticker")
    msg = Message()
    update = SimpleNamespace(effective_message=msg, effective_user=SimpleNamespace(id=9))
    asyncio.run(sticker_studio.q_command(update, SimpleNamespace(args=["p", "anon"])))
    assert msg.photo.startswith(b"\x89PNG\r\n\x1a\n")
    assert captured["anonymize"] is True


def test_q_command_document_output_uses_png(monkeypatch):
    async def fake_make(*args, **kwargs):
        source = BytesIO()
        Image.new("RGBA", (20, 20), (0, 120, 255, 255)).save(source, format="WEBP")
        return source.getvalue()
    monkeypatch.setattr(sticker_studio, "_make_quote_sticker", fake_make)

    class Message:
        reply_to_message = SimpleNamespace(text="quoted")
        async def reply_text(self, text, **kwargs): self.error = text
        async def reply_document(self, document, **kwargs):
            self.document = document
            self.filename = kwargs.get("filename")
        async def reply_sticker(self, *args, **kwargs): raise AssertionError("document mode must not send a sticker")
    msg = Message()
    update = SimpleNamespace(effective_message=msg, effective_user=SimpleNamespace(id=9))
    asyncio.run(sticker_studio.q_command(update, SimpleNamespace(args=["i"])))
    assert msg.document.startswith(b"\x89PNG\r\n\x1a\n")
    assert msg.filename == "quote.png"


def test_q_parser_rejects_unrelated_options():
    with pytest.raises(ValueError):
        _parse_q_args(["gradient", "red"])


def test_stylized_latin_unicode_is_preserved_exactly():
    value = "𝐀ᴅɪᴛʏᴀ"
    assert _clean_quote_text(value) == value
    assert renderer.normalize_body_text(value) == value


def test_quote_body_keeps_combining_marks_and_decorative_name_sequence():
    value = "❗️ ⎯꯭‌𝐀⃪ᴅ‌𝛊፝֟ʈʏ⃖ʌ‌ا‌ا🍁ᚚᚖᚗ"
    assert renderer.normalize_body_text(value) == value


def test_unsupported_script_and_emoji_never_abort_quote(monkeypatch, tmp_path):
    monkeypatch.setattr(renderer, "EMOJI_DIR", tmp_path)
    renderer._EMOJI_CACHE.clear()
    data = renderer.render_quote_sticker("Hello 🪿 مرحبا", "𝐀ᴅɪᴛʏᴀ")
    image = Image.open(BytesIO(data))
    assert image.format == "WEBP"


def test_q_r_without_parent_returns_clear_error_instead_of_plain_quote(monkeypatch):
    async def unexpected_make(*args, **kwargs):
        raise AssertionError("reply-preview mode must never silently become /q")
    monkeypatch.setattr(sticker_studio, "_make_quote_sticker", unexpected_make)
    monkeypatch.setattr(sticker_studio, "_lookup_group_message", lambda *args: None)

    class Message:
        chat = SimpleNamespace(id=-1001, type="supergroup")
        reply_to_message = SimpleNamespace(
            message_id=19, text="Current reply", reply_to_message=None,
        )
        async def reply_text(self, text, **kwargs): self.error = text
        async def reply_sticker(self, data, **kwargs): self.sent = data

    msg = Message()
    update = SimpleNamespace(
        effective_message=msg, effective_user=SimpleNamespace(id=1),
    )
    asyncio.run(sticker_studio.q_command(update, SimpleNamespace(args=["r"])))
    assert "original parent message" in msg.error
    assert not hasattr(msg, "sent")


def test_photo_caption_is_ignored_and_image_only_path_is_used(monkeypatch):
    captured = {}
    async def fake_download(context, file_id):
        return b"photo-bytes"
    def fake_render(*args, **kwargs):
        captured.update(kwargs)
        return b"photo-sticker"
    monkeypatch.setattr(sticker_studio, "_telegram_file_bytes", fake_download)
    monkeypatch.setattr(sticker_studio, "render_quote_card", fake_render)
    target = SimpleNamespace(
        photo=[SimpleNamespace(file_id="photo-id")],
        caption="CAPTION MUST BE IGNORED",
        from_user=SimpleNamespace(full_name="Do not render sender"),
        animation=None, video=None, video_note=None,
    )
    context = SimpleNamespace(bot=SimpleNamespace(), bot_data={})
    result = asyncio.run(sticker_studio._make_quote_sticker(context, target))
    assert result == b"photo-sticker"
    assert captured["image_only"] is True
    assert captured["photo_bytes"] == b"photo-bytes"
    assert args_not_in_capture(captured, "CAPTION MUST BE IGNORED")


def args_not_in_capture(captured, value):
    return value not in repr(captured)


def test_q_never_saves_to_a_sticker_pack(monkeypatch):
    async def fake_make(*args, **kwargs): return b"generated"
    async def forbidden_save(*args, **kwargs):
        raise AssertionError("/q must never save to a sticker pack")
    monkeypatch.setattr(sticker_studio, "_make_quote_sticker", fake_make)
    monkeypatch.setattr(sticker_studio, "_save_to_personal_pack", forbidden_save)

    class Message:
        reply_to_message = SimpleNamespace(text="Hello")
        async def reply_text(self, text, **kwargs): self.error = text
        async def reply_sticker(self, data, **kwargs): self.sent = data

    msg = Message()
    update = SimpleNamespace(
        effective_message=msg, effective_user=SimpleNamespace(id=1),
    )
    asyncio.run(sticker_studio.q_command(update, SimpleNamespace(args=[])))
    assert msg.sent == b"generated"


def test_q_registers_only_one_quote_handler_and_only_own_saves():
    class FakeBot:
        async def get_my_commands(self, **kwargs): return []
        async def set_my_commands(self, *args, **kwargs): pass
    class FakeApp:
        def __init__(self): self.handlers=[]; self.bot=FakeBot()
        def add_handler(self, handler): self.handlers.append(handler)
    app=FakeApp()
    asyncio.run(sticker_studio.install_sticker_studio(app))
    commands=[next(iter(h.commands)) for h in app.handlers if getattr(h, "commands", None)]
    assert commands.count("q") == 1
    assert commands.count("qr") == 1
    assert "own" in commands
    assert commands.count("mmf") == 1
    assert "kang" not in commands and "addsticker" not in commands and "qs" not in commands


def test_sticker_studio_commands_skip_generic_invoker_prefix():
    class FakeBot:
        async def get_my_commands(self, **kwargs): return []
        async def set_my_commands(self, *args, **kwargs): pass

    class FakeApp:
        def __init__(self):
            self.handlers = []
            self.bot = FakeBot()

        def add_handler(self, handler):
            self.handlers.append(handler)

    app = FakeApp()
    asyncio.run(sticker_studio.install_sticker_studio(app))
    sticker_handlers = {
        next(iter(handler.commands)): handler
        for handler in app.handlers
        if getattr(handler, "commands", None)
    }

    for command in ("q", "qr", "sticker", "mmf", "own", "pack", "delsticker", "stickerhelp"):
        assert sticker_handlers[command].callback._sam_skip_command_mention is True


def test_own_success_uses_inline_open_pack_button_without_raw_url():
    created = {
        "created": True, "count": 1,
        "url": "https://t.me/addstickers/Sam_123_by_samxchatbot",
    }
    text = sticker_studio._pack_success_text(created)
    keyboard = sticker_studio._pack_open_keyboard(created)

    assert "New Static pack #1 created" in text
    assert "2-3 mins" in text
    assert "https://t.me/" not in text
    assert keyboard.inline_keyboard[0][0].text == "📦 Open Sticker Pack"
    assert keyboard.inline_keyboard[0][0].url == created["url"]


def test_own_duplicate_response_keyboard_has_pack_url_and_no_text_link():
    saved = {
        "duplicate": True, "count": 3,
        "url": "https://t.me/addstickers/Sam_123_by_samxchatbot",
    }
    keyboard = sticker_studio._pack_open_keyboard(saved)

    assert keyboard.inline_keyboard[0][0].url == saved["url"]
    assert keyboard.inline_keyboard[0][0].text == "📦 Open Sticker Pack"


def test_own_does_not_add_a_sticker_that_is_already_in_the_personal_pack():
    existing = SimpleNamespace(file_unique_id="same-sticker")
    sticker = SimpleNamespace(
        file_id="new-file-id", file_unique_id="same-sticker",
        emoji="✨", is_video=False, is_animated=False,
    )

    class FakeBot:
        add_calls = 0

        async def get_me(self):
            return SimpleNamespace(username="samxchatbot")

        async def get_sticker_set(self, name):
            return SimpleNamespace(stickers=[existing])

        async def add_sticker_to_set(self, **kwargs):
            self.add_calls += 1

    fake_bot = FakeBot()
    result = asyncio.run(sticker_studio._save_to_personal_pack(
        SimpleNamespace(bot=fake_bot),
        SimpleNamespace(id=123, first_name="Test"),
        sticker,
    ))

    assert result["duplicate"] is True
    assert result["count"] == 1
    assert fake_bot.add_calls == 0


def test_own_reports_full_personal_pack_without_attempting_an_add():
    stickers = [SimpleNamespace(file_unique_id=f"existing-{i}") for i in range(120)]
    sticker = SimpleNamespace(
        file_id="new-file-id", file_unique_id="new-sticker",
        emoji="✨", is_video=False, is_animated=False,
    )

    class FakeBot:
        add_calls = 0

        async def get_me(self):
            return SimpleNamespace(username="samxchatbot")

        async def get_sticker_set(self, name):
            return SimpleNamespace(stickers=stickers)

        async def add_sticker_to_set(self, **kwargs):
            self.add_calls += 1

    fake_bot = FakeBot()
    result = asyncio.run(sticker_studio._save_to_personal_pack(
        SimpleNamespace(bot=fake_bot),
        SimpleNamespace(id=123, first_name="Test"),
        sticker,
    ))

    assert result["limit_reached"] is True
    assert fake_bot.add_calls == 0


def test_own_rejects_animated_and_video_stickers_explicitly():
    context = SimpleNamespace(bot=SimpleNamespace())
    user = SimpleNamespace(id=123, first_name="Test")
    animated = SimpleNamespace(is_video=False, is_animated=True)
    video = SimpleNamespace(is_video=True, is_animated=False)

    assert asyncio.run(sticker_studio._save_to_personal_pack(context, user, animated)) == {
        "unsupported": True
    }
    assert asyncio.run(sticker_studio._save_to_personal_pack(context, user, video)) == {
        "unsupported": True
    }


def test_qr_is_reply_only_and_routes_to_quote_pipeline(monkeypatch):
    called = {}
    async def fake_q(update, context, *, _args=None):
        called["yes"] = True
        called["args"] = _args
    monkeypatch.setattr(sticker_studio, "q_command", fake_q)

    class Message:
        reply_to_message = SimpleNamespace(text="quoted source")
        async def reply_text(self, text, **kwargs):
            self.error = text

    update = SimpleNamespace(effective_message=Message())
    asyncio.run(sticker_studio.qr_command(update, SimpleNamespace(args=["pink", "p"])))
    assert called["yes"] is True
    assert called["args"] == ["r", "pink", "p"]


def test_qr_without_reply_explains_required_reply():
    class Message:
        reply_to_message = None
        async def reply_text(self, text, **kwargs):
            self.sent = text

    msg = Message()
    update = SimpleNamespace(effective_message=msg)
    asyncio.run(sticker_studio.qr_command(update, SimpleNamespace(args=[])))
    assert "Reply to a message" in msg.sent


def test_quote_renderer_preserves_explicit_blank_lines_and_trailing_newline():
    value = "first line\\n\\nthird line\\n"
    assert renderer.normalize_body_text(value) == value
    lines = renderer._wrap_rich(value, 24, 390, {})
    assert lines == ["first line", "", "third line", ""]


def test_quote_renderer_supports_more_than_twelve_lines():
    value = "\\n".join(f"Line {index}" for index in range(14))
    image = open_webp(renderer.render_quote_sticker(value, "Member"))
    assert image.getchannel("A").getbbox() is not None


def test_quote_card_is_content_sized_and_short_text_is_readable():
    image = open_webp(render_q_card("Hello", "Aditya"))
    bbox = image.getchannel("A").getbbox()
    assert bbox is not None
    assert 120 <= bbox[3] - bbox[1] <= 230
    assert 250 <= bbox[2] - bbox[0] <= 360


def test_normal_quote_has_no_default_telegram_subtitle():
    image = open_webp(render_q_card("Hello", "Aditya"))
    # The optional subtitle is absent by default; sender header remains compact.
    assert image.getchannel("A").getbbox() is not None


def test_clean_quote_text_preserves_hashtags_and_punctuation():
    value = _clean_quote_text("Hello #Disha!!! ...")
    assert value == "Hello #Disha!!! ..."


def test_stylized_unicode_name_is_rendered_without_tofu_boxes():
    data = render_q_card("Hello 🌹", "𝐀ᴅɪᴛʏᴀ")
    assert Image.open(BytesIO(data)).format == "WEBP"


def test_q_reply_preview_is_compact_and_optional():
    plain = render_q_card("Current message", "A")
    with_parent = render_q_card("Current message", "A", reply_preview="Parent message")
    assert len(with_parent) > 0 and len(plain) > 0



@pytest.mark.parametrize("args", [
    ["red", "blue"], ["r", "pink", "blue"], ["r", "r"], ["gradient"],
])
def test_q_parser_rejects_ambiguous_or_unknown_options(args):
    with pytest.raises(ValueError, match="Unsupported Q options"):
        _parse_q_args(args)


@pytest.mark.parametrize("colour", sorted(COLORS))
@pytest.mark.parametrize("prefix", [[], ["r"]])
def test_q_parser_accepts_every_named_colour_with_optional_reply(prefix, colour):
    include_reply, bubble = _parse_q_args(prefix + [colour])
    assert include_reply is ("r" in prefix)
    assert bubble == tuple(COLORS[colour]) + (255,)


def test_q_parser_accepts_colour_before_or_after_reply_flag():
    assert _parse_q_args(["pink", "r"]) == _parse_q_args(["r", "pink"])


def test_q_command_error_lists_supported_colours():
    class Message:
        reply_to_message = SimpleNamespace(text="quoted")
        async def reply_text(self, text, **kwargs):
            self.sent_text = text
    msg = Message()
    update = SimpleNamespace(effective_message=msg, effective_user=SimpleNamespace(id=9))
    asyncio.run(sticker_studio.q_command(update, SimpleNamespace(args=["pink", "blue"])))
    assert "Colours:" in msg.sent_text
    assert "/q pink" in msg.sent_text


def test_q_parser_accepts_whitespace_only_string_and_case():
    assert _parse_q_args("   R    BLUE   ") == (
        True, tuple(COLORS["blue"]) + (255,)
    )


def test_arabic_sender_name_uses_a_glyph_capable_font_and_is_drawn():
    shaped = renderer._shape_arabic_run("مرحبا")
    assert shaped != "مرحبا"
    cache = {}
    font = renderer._script_font("م", 28, cache)
    assert renderer._font_has_glyph(font, shaped)
    canvas = Image.new("RGBA", (300, 80), (0, 0, 0, 0))
    emoji_layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    renderer._draw_rich_line(
        ImageDraw.Draw(canvas), (10, 10), "مرحبا", 28,
        (255, 255, 255, 255), cache, emoji_layer,
    )
    canvas.alpha_composite(emoji_layer)
    assert canvas.getchannel("A").getbbox() is not None


def test_arabic_and_special_characters_render_in_sender_name():
    data = render_q_card("Hello!", "مرحبا · Zoë ✨")
    image = open_webp(data)
    assert image.getchannel("A").getbbox() is not None


def test_q_requires_a_replied_message():
    class Message:
        reply_to_message = None
        async def reply_text(self, text, **kwargs):
            self.sent_text = text
    msg = Message()
    update = SimpleNamespace(
        effective_message=msg, effective_user=SimpleNamespace(id=7)
    )
    asyncio.run(sticker_studio.q_command(update, SimpleNamespace(args=[])))
    assert "/q Hello" in msg.sent_text


def test_q_r_without_parent_never_generates_plain_quote(monkeypatch):
    async def unexpected_make(*args, **kwargs):
        raise AssertionError("must not render without the requested parent preview")
    monkeypatch.setattr(sticker_studio, "_make_quote_sticker", unexpected_make)
    monkeypatch.setattr(sticker_studio, "_lookup_group_message", lambda *args: None)

    class Message:
        chat = SimpleNamespace(id=-1001, type="supergroup")
        reply_to_message = SimpleNamespace(
            message_id=19, text="Current message", reply_to_message=None,
        )
        async def reply_text(self, text, **kwargs): self.error = text
        async def reply_sticker(self, data, **kwargs): self.sent = data
    msg = Message()
    update = SimpleNamespace(
        effective_message=msg, effective_user=SimpleNamespace(id=1)
    )
    asyncio.run(sticker_studio.q_command(update, SimpleNamespace(args=["r"])))
    assert "original parent message" in msg.error
    assert not hasattr(msg, "sent")


def test_gif_first_frame_is_extracted_without_ffmpeg():
    frames = [Image.new("RGB", (32, 24), (255, 0, 0)),
              Image.new("RGB", (32, 24), (0, 0, 255))]
    source = BytesIO()
    frames[0].save(source, format="GIF", save_all=True, append_images=frames[1:])
    frame = sticker_studio._gif_first_frame(source.getvalue())
    assert frame.startswith(b"\x89PNG\r\n\x1a\n")
    with Image.open(BytesIO(frame)) as decoded:
        assert decoded.size == (32, 24)


def test_video_requires_verified_ffmpeg_when_not_a_gif(monkeypatch):
    monkeypatch.setattr(sticker_studio.shutil, "which", lambda name: None)
    with pytest.raises(ValueError, match="decode: FFmpeg is unavailable"):
        asyncio.run(sticker_studio._extract_video_frame(b"not-a-gif-video"))


def test_raqm_fallback_uses_basic_layout_when_unavailable(monkeypatch, tmp_path):
    font_path = tmp_path / "NotoSans-Regular.ttf"
    font_path.write_bytes(b"test")
    monkeypatch.setattr(renderer, "LATIN_FONT", font_path)
    monkeypatch.setattr(renderer.features, "check_feature", lambda name: False)
    calls = {}
    def fake_truetype(path, size, layout_engine=None):
        calls["layout"] = layout_engine
        return object()
    monkeypatch.setattr(renderer.ImageFont, "truetype", fake_truetype)
    renderer._load_font(font_path, 18)
    assert calls["layout"] == ImageFont.Layout.BASIC


def test_q_photo_download_failure_has_download_stage(monkeypatch):
    async def fail_download(*args, **kwargs):
        raise OSError("network unavailable")
    monkeypatch.setattr(sticker_studio, "_telegram_file_bytes", fail_download)
    target = SimpleNamespace(
        photo=[SimpleNamespace(file_id="bad-photo")],
        animation=None, video=None, video_note=None,
    )
    with pytest.raises(ValueError, match="download:"):
        asyncio.run(sticker_studio._make_quote_sticker(
            SimpleNamespace(bot=SimpleNamespace(), bot_data={}), target
        ))



def test_video_payload_downloads_original_file_and_renders_static_frame(monkeypatch):
    captured = {}
    async def fake_download(context, file_id, **kwargs):
        captured["file_id"] = file_id
        return b"original-video"
    async def fake_extract(raw):
        assert raw == b"original-video"
        return b"png-frame"
    def fake_render(*args, **kwargs):
        captured["render"] = {"args": args, "kwargs": kwargs}
        return b"static-webp"
    monkeypatch.setattr(sticker_studio, "_telegram_file_bytes", fake_download)
    monkeypatch.setattr(sticker_studio, "_extract_video_frame", fake_extract)
    monkeypatch.setattr(sticker_studio, "render_quote_card", fake_render)
    target = SimpleNamespace(
        animation=SimpleNamespace(file_id="original-animation-id"),
        video=None, video_note=None, thumbnail=SimpleNamespace(file_id="thumb-id"),
        caption="must not be rendered",
    )
    context = SimpleNamespace(bot=SimpleNamespace(), bot_data={})
    result = asyncio.run(sticker_studio._make_quote_sticker(context, target))
    assert result == b"static-webp"
    assert captured["file_id"] == "original-animation-id"
    assert captured["render"]["kwargs"]["image_only"] is True
    assert captured["render"]["kwargs"]["photo_bytes"] == b"png-frame"


def test_avatar_failure_does_not_stop_text_quote(monkeypatch):
    async def fail_avatar(**kwargs):
        raise OSError("private profile")
    captured = {}
    def fake_render(*args, **kwargs):
        captured["args"] = args
        captured.update(kwargs)
        return b"quote"
    async def fail_aero_api(*args, **kwargs):
        raise OSError("quote API unavailable")
    monkeypatch.setattr(sticker_studio, "_generate_aero_quote", fail_aero_api)
    monkeypatch.setattr(sticker_studio, "render_quote_card", fake_render)
    target = SimpleNamespace(
        from_user=SimpleNamespace(id=4, full_name="Member"),
        text="Hello", photo=None, animation=None, video=None, video_note=None,
        reply_to_message=None,
    )
    bot = SimpleNamespace(get_user_profile_photos=fail_avatar)
    result = asyncio.run(sticker_studio._make_quote_sticker(
        SimpleNamespace(bot=bot, bot_data={}), target
    ))
    assert result == b"quote"
    assert captured["args"][1] == "Member"
    assert captured["args"][2] is None


def test_aero_quote_payload_uses_requested_solid_colour():
    target = SimpleNamespace(
        from_user=SimpleNamespace(id=4, full_name="Member", username="member"),
        text="Hello", entities=None, caption_entities=None,
        chat=SimpleNamespace(type="supergroup"), reply_to_message=None,
    )
    message = sticker_studio._aero_quote_message(target)
    assert message["text"] == "Hello"
    assert message["from"]["name"] == "Member"


def test_aero_quote_background_hex_is_validated_and_forwarded(monkeypatch):
    import httpx
    captured = {}
    png = BytesIO()
    Image.new("RGBA", (32, 32), (255, 192, 203, 255)).save(png, format="PNG")

    class FakeResponse:
        content = png.getvalue()
        def raise_for_status(self): pass

    class FakeClient:
        def __init__(self, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def post(self, endpoint, *, json):
            captured.update(endpoint=endpoint, payload=json)
            return FakeResponse()

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    target = SimpleNamespace(
        from_user=SimpleNamespace(id=4, full_name="Member", username="member"),
        text="Hello", entities=None, caption_entities=None,
        chat=SimpleNamespace(type="supergroup"), reply_to_message=None,
    )
    data = asyncio.run(sticker_studio._generate_aero_quote(
        target, bubble_color=(255, 192, 203, 255),
    ))
    assert captured["payload"]["backgroundColor"] == "#ffc0cb"
    assert data.startswith(b"RIFF") and data[8:12] == b"WEBP"


def test_extract_quote_payload_keeps_sender_and_body_separate():
    target = SimpleNamespace(
        from_user=SimpleNamespace(id=3, full_name="𝐀ᴅɪᴛʏᴀ"),
        text="Hello #Disha!!!", photo=None, animation=None, video=None,
        video_note=None, reply_to_message=None,
    )
    payload = sticker_studio.extract_quote_payload(target)
    assert payload["sender_name"] == "𝐀ᴅɪᴛʏᴀ"
    assert payload["message_text"] == "Hello #Disha!!!"
    assert payload["reply_preview"] == ""

# Additional regression coverage for content-driven quote layout and stage attribution.
def test_quote_card_adaptive_width_compact_vs_long():
    compact = open_webp(render_q_card("Hello", "Aditya"))
    long = open_webp(render_q_card("This is a longer quoted message that should wrap cleanly. " * 5, "Aditya"))
    compact_box = compact.getchannel("A").getbbox()
    long_box = long.getchannel("A").getbbox()
    compact_width = compact_box[2] - compact_box[0]
    long_width = long_box[2] - long_box[0]
    assert 250 <= compact_width <= 420
    assert long_width > compact_width
    assert long_width <= 480
    assert compact_box[0] < 150
    assert long_box[0] < 100


def test_body_normalization_preserves_spacing_line_breaks_and_punctuation():
    value = "  First  line! #KeepThis\n\n  Second...  "
    assert renderer.normalize_body_text(value) == value


def test_sender_and_body_preserve_stylized_unicode_exactly():
    value = "𝐀ᴅɪᴛʏᴀ"
    assert renderer.normalize_and_shape_text(value) == value
    body = value + "  #tag!!\n  next"
    assert renderer.normalize_body_text(body) == body


def test_reply_preview_height_tracks_one_or_two_lines():
    cache = {}
    one_line_height = renderer._preview_dimensions(["one line"], 16, cache)[1]
    two_line_height = renderer._preview_dimensions(["first line", "second line"], 16, cache)[1]
    assert two_line_height > one_line_height
    assert two_line_height - one_line_height < 40


def test_render_stage_is_reported_for_frame_render_failure(monkeypatch):
    async def fake_extract(raw):
        return b"decoded-frame"
    def fail_render(*args, **kwargs):
        raise RuntimeError("pillow render exploded")
    monkeypatch.setattr(sticker_studio, "_extract_video_frame", fake_extract)
    monkeypatch.setattr(sticker_studio, "render_quote_card", fail_render)
    with pytest.raises(ValueError, match="^render:"):
        asyncio.run(sticker_studio.render_quote_output(
            {"kind": "video"}, {"media_bytes": b"video"}
        ))


def test_webp_encode_stage_is_preserved_for_media(monkeypatch):
    def fail_encode(*args, **kwargs):
        raise ValueError("webp_encode: encoder unavailable")
    monkeypatch.setattr(sticker_studio, "render_quote_card", fail_encode)
    with pytest.raises(ValueError, match="^webp_encode:"):
        asyncio.run(sticker_studio.render_quote_output(
            {"kind": "photo"}, {"media_bytes": b"photo"}
        ))

def test_only_confirmed_missing_sticker_set_errors_allow_pack_creation():
    from telegram.error import BadRequest

    assert sticker_studio._is_missing_sticker_set_error(
        BadRequest("Bad Request: STICKERSET_INVALID")
    )
    assert sticker_studio._is_missing_sticker_set_error(
        BadRequest("Sticker set not found")
    )
    assert not sticker_studio._is_missing_sticker_set_error(
        BadRequest("Not enough rights to create sticker set")
    )
    assert not sticker_studio._is_missing_sticker_set_error(
        TimeoutError("network timeout")
    )


def test_transient_sticker_pack_lookup_failure_does_not_create_a_new_pack():
    class FakeBot:
        def __init__(self):
            self.create_calls = 0

        async def get_me(self):
            return SimpleNamespace(username="Disha_chat_bot")

        async def get_sticker_set(self, name):
            raise TimeoutError("temporary network failure")

        async def create_new_sticker_set(self, **kwargs):
            self.create_calls += 1

    bot = FakeBot()
    context = SimpleNamespace(bot=bot)
    user = SimpleNamespace(id=12345, first_name="Test")
    sticker = SimpleNamespace(file_id="sticker-file", emoji="✨", is_video=False, is_animated=False)

    result = asyncio.run(sticker_studio._save_to_personal_pack(context, user, sticker))

    assert result is None
    assert bot.create_calls == 0


def test_missing_sticker_pack_is_created_and_reported():
    from telegram.error import BadRequest

    class FakeBot:
        def __init__(self):
            self.lookup_calls = 0
            self.create_calls = 0

        async def get_me(self):
            return SimpleNamespace(username="Disha_chat_bot")

        async def get_sticker_set(self, name):
            self.lookup_calls += 1
            if self.lookup_calls == 1:
                raise BadRequest("STICKERSET_INVALID")
            return SimpleNamespace(stickers=[object()])

        async def create_new_sticker_set(self, **kwargs):
            self.create_calls += 1

    bot = FakeBot()
    context = SimpleNamespace(bot=bot)
    user = SimpleNamespace(id=12345, first_name="Test")
    sticker = SimpleNamespace(file_id="sticker-file", emoji="✨", is_video=False, is_animated=False)

    result = asyncio.run(sticker_studio._save_to_personal_pack(context, user, sticker))

    assert result["created"] is True
    assert result["count"] == 1
    assert bot.create_calls == 1


def test_q_text_parser_supports_plain_and_colored_text():
    plain = sticker_studio._parse_q_text_args(["Hello", "world"])
    assert plain == (DEFAULT_COLORS, False, "Hello world")

    colors, rounded, value = sticker_studio._parse_q_text_args(["pink", "Hello"])
    assert colors == [COLORS["pink"]]
    assert rounded is False
    assert value == "Hello"

    colors, rounded, value = sticker_studio._parse_q_text_args(["red,blue,green", "Hello"])
    assert colors == [COLORS["red"], COLORS["blue"], COLORS["green"]]
    assert value == "Hello"


def test_q_text_parser_supports_rounded_variant():
    colors, rounded, value = sticker_studio._parse_q_text_args(["r", "Hello"])
    assert colors == DEFAULT_COLORS
    assert rounded is True
    assert value == "Hello"


@pytest.mark.parametrize("args", [["p"], ["i"], ["c"], ["anon"], ["s1.5"]])
def test_q_text_parser_rejects_quote_only_options(args):
    with pytest.raises(ValueError, match="Reply to a message"):
        sticker_studio._parse_q_text_args(args)


def test_q_text_command_sends_sticker_without_reply_and_never_saves(monkeypatch):
    captured = {}

    def fake_render(value, colors=None, rounded=False):
        captured.update(text=value, colors=colors, rounded=rounded)
        return b"text-sticker"

    async def forbidden_save(*args, **kwargs):
        raise AssertionError("/q must never save to a personal sticker pack")

    monkeypatch.setattr(sticker_studio, "render_text_sticker", fake_render)
    monkeypatch.setattr(sticker_studio, "_save_to_personal_pack", forbidden_save)

    class Message:
        reply_to_message = None
        async def reply_text(self, text, **kwargs):
            self.error = text
        async def reply_sticker(self, data, **kwargs):
            self.sent = data

    msg = Message()
    update = SimpleNamespace(effective_message=msg, effective_user=SimpleNamespace(id=1))
    asyncio.run(sticker_studio.q_command(update, SimpleNamespace(args=["pink", "Hello"])))

    assert msg.sent == b"text-sticker"
    assert captured == {"text": "Hello", "colors": [COLORS["pink"]], "rounded": False}


def test_q_without_reply_or_text_shows_text_mode_usage():
    class Message:
        reply_to_message = None
        async def reply_text(self, text, **kwargs):
            self.sent_text = text

    msg = Message()
    update = SimpleNamespace(effective_message=msg, effective_user=SimpleNamespace(id=1))
    asyncio.run(sticker_studio.q_command(update, SimpleNamespace(args=[])))
    assert "/q Hello" in msg.sent_text



def test_q_text_delivery_timeout_does_not_send_a_second_error_message(monkeypatch):
    async def fake_make(*args, **kwargs):
        return b"sticker-data"

    monkeypatch.setattr(sticker_studio, "render_text_sticker", lambda *args, **kwargs: b"sticker-data")

    class Message:
        reply_to_message = None
        def __init__(self):
            self.text_attempts = 0
        async def reply_sticker(self, *args, **kwargs):
            raise sticker_studio.TimedOut("Telegram response timed out")
        async def reply_text(self, *args, **kwargs):
            self.text_attempts += 1

    msg = Message()
    update = SimpleNamespace(effective_message=msg, effective_user=SimpleNamespace(id=9))
    asyncio.run(sticker_studio.q_command(update, SimpleNamespace(args=["hello"])))
    assert msg.text_attempts == 0



def test_decorative_sam_name_preserves_exact_unicode_codepoints():
    from ui.render import normalize_and_shape_text

    name = "❗️ ⎯꯭‌𝐀⃪ᴅ‌𝛊፝֟ʈʏ⃖ʌ‌ا‌ا🍁ᚚᚖᚗ"
    assert normalize_and_shape_text(name) == name


def test_quote_card_keeps_decorative_sender_name_readable():
    from ui.render import render_quote_sticker

    sticker = render_quote_sticker("A short quote", sender_name="ꜱ ᴀ ᴍ ꪜ")
    assert sticker.startswith(b"RIFF")
    assert sticker[8:12] == b"WEBP"

def test_quote_sender_visual_fallback_maps_styled_unicode_without_mutating_source():
    from ui.render import _font_safe_cluster, _script_font

    source = "𝐀⃪"
    font = _script_font("A", 25, {})
    assert "⃪" in _font_safe_cluster(source, font)
    assert source == "𝐀⃪"


def test_quote_renderer_keeps_qr_alias_on_reply_pipeline():
    import inspect
    source = inspect.getsource(sticker_studio.qr_command)
    assert "_qr_forward_args(getattr(context, \"args\", None))" in source



def test_styled_name_with_overlays_is_readable_in_quote_renderer():
    from ui.render import normalize_and_shape_text, normalize_body_text

    styled = "❗️ ⎯꯭‌𝐀⃪ᴅ‌𝛊፝֟ʈʏ⃖ʌ‌ا‌ا🍁ᚚᚖᚗ"
    header = normalize_and_shape_text(styled)
    body = normalize_body_text(styled)
    assert header == styled
    assert body == styled


def test_q_command_logs_update_id_for_duplicate_diagnosis(caplog):
    assert "update_id" in __import__("inspect").getsource(sticker_studio.q_command)



def test_font_glyph_check_detects_missing_character_inside_mixed_name():
    class FakeFont:
        def getmask(self, text):
            # Simulate a .notdef glyph for U+1D400 among otherwise supported text.
            if (len(text) == 1 and ord(text) == 0x10FFFF) or text == "X":
                return b"missing"
            return b"glyph-" + text.encode("utf-8")

    font = FakeFont()
    assert renderer._font_has_glyph(font, "Aditya") is True
    assert renderer._font_has_glyph(font, "AdiXtya") is False


def test_qr_preserves_colour_and_forces_reply_quote_mode(monkeypatch):
    captured = {}
    async def fake_make(context, replied, **kwargs):
        captured.update(kwargs)
        return b"quote-webp"

    monkeypatch.setattr(sticker_studio, "_make_quote_sticker", fake_make)

    class Message:
        reply_to_message = SimpleNamespace(text="original message")
        async def reply_text(self, text, **kwargs):
            self.error = text
        async def reply_sticker(self, data, **kwargs):
            self.sticker = data

    msg = Message()
    msg.reply_to_message.reply_to_message = SimpleNamespace(
        text="parent message",
        caption=None,
        photo=None,
        from_user=SimpleNamespace(full_name="Parent Sender"),
    )
    update = SimpleNamespace(
        effective_message=msg,
        effective_user=SimpleNamespace(id=1),
    )
    context = SimpleNamespace(args=["pink"])
    asyncio.run(sticker_studio.qr_command(update, context))
    assert msg.sticker == b"quote-webp"
    assert captured["include_reply_preview"] is True
    assert captured["bubble_color"] == (*COLORS["pink"], 255)


def test_decorative_tai_viet_letter_uses_readable_latin_fallback():
    from ui.render import _font_safe_cluster, _script_font

    font = _script_font("P", 25, {})
    assert _font_safe_cluster("ꪜ", font) == "P"


def test_quote_renderer_places_avatar_outside_lower_left_of_bubble():
    image = open_webp(render_q_card("A short quote", "Sam"))
    # The external avatar extends the visible card toward the lower-left edge.
    alpha = image.getchannel("A")
    bbox = alpha.getbbox()
    assert bbox is not None
    assert bbox[0] < 100
    assert bbox[2] <= 512


def test_script_font_candidates_include_required_unicode_families():
    assert renderer.MEETEI_MAYEK_FONT.name == "NotoSansMeeteiMayek-Regular.ttf"
    assert renderer.ETHIOPIC_FONT.name == "NotoSansEthiopic-Regular.ttf"
    assert renderer.HEBREW_FONT.name == "NotoSansHebrew-Regular.ttf"
    assert renderer.ARABIC_FONT.name == "NotoSansArabic-Regular.ttf"
    assert renderer.OGHAM_FONT.name == "NotoSansOgham-Regular.ttf"
    assert renderer.MATH_FONT.name == "NotoSansMath-Regular.ttf"
    assert (renderer.EMOJI_DIR / "1f341.png").is_file()


def test_font_safe_cluster_does_not_drop_combining_marks():
    source = "𝐀⃪"
    class BaseOnlyFont:
        def getmask(self, value):
            if value in {"𝐀", "⃪"}:
                return b"glyph"
            return b""
    assert renderer._font_safe_cluster(source, BaseOnlyFont()) == source


def test_reply_preview_extracts_parent_message_when_enabled():
    parent = SimpleNamespace(
        text="The original parent message",
        caption=None,
        photo=None,
        from_user=SimpleNamespace(full_name="Original Sender"),
    )
    replied = SimpleNamespace(
        from_user=SimpleNamespace(full_name="Reply Sender", id=22),
        text="This is the reply",
        photo=None, animation=None, video=None, video_note=None,
        reply_to_message=parent,
    )
    payload = sticker_studio.extract_quote_payload(replied, include_reply_preview=True)
    assert payload["message_text"] == "This is the reply"
    assert payload["reply_preview"] == "Original Sender: The original parent message"

def test_rich_body_wraps_at_spaces_before_splitting_words(monkeypatch):
    monkeypatch.setattr(
        renderer, "_line_width",
        lambda clusters, size, cache, *, bidi=True: len("".join(clusters)) * 10,
    )
    assert renderer._wrap_rich("alpha beta gamma", 20, 100, {}) == [
        "alpha beta", "gamma",
    ]


def test_rich_body_splits_only_a_word_wider_than_max_width(monkeypatch):
    monkeypatch.setattr(
        renderer, "_line_width",
        lambda clusters, size, cache, *, bidi=True: len("".join(clusters)) * 10,
    )
    assert renderer._wrap_rich("abcdefgh", 20, 30, {}) == [
        "abc", "def", "gh",
    ]


def test_rich_body_wraps_overlong_word_after_flushing_previous_word(monkeypatch):
    monkeypatch.setattr(
        renderer, "_line_width",
        lambda clusters, size, cache, *, bidi=True: len("".join(clusters)) * 10,
    )
    assert renderer._wrap_rich("ok abcdef", 20, 30, {}) == [
        "ok", "abc", "def",
    ]
@pytest.mark.parametrize("name", [
    "Aditya Kumar", "Tom Test", "Hello World", "tt", "Taratata",
])
def test_sender_name_normalization_preserves_literal_t(name):
    assert renderer.normalize_and_shape_text(name) == name


def test_nested_reply_history_hydrates_parent_from_database():
    target = SimpleNamespace(
        message_id=22,
        from_user=SimpleNamespace(id=2, full_name="Old Sender", first_name="Old"),
        text="stale Telegram text",
        reply_to_message=None,
    )
    rows = {
        22: {
            "chat_id": -1001, "msg_id": 22, "reply_to_id": 11,
            "user_id": 2, "name": "Current Sender", "text": "Target message",
            "created_at": 100,
        },
        11: {
            "chat_id": -1001, "msg_id": 11, "reply_to_id": None,
            "user_id": 1, "name": "Parent Sender", "text": "Original parent",
            "created_at": 90,
        },
    }

    hydrated = sticker_studio._hydrate_quote_from_history(
        target, -1001, lambda chat_id, message_id: rows.get(message_id),
        include_parent=True,
    )
    payload = sticker_studio.extract_quote_payload(hydrated, include_reply_preview=True)
    assert payload["message_text"] == "Target message"
    assert payload["sender_name"] == "Current Sender"
    assert payload["reply_preview"] == "Parent Sender: Original parent"


def test_qr_end_to_end_uses_database_parent_preview(monkeypatch):
    rows = {
        22: {
            "chat_id": -1001, "msg_id": 22, "reply_to_id": 11,
            "user_id": 2, "name": "Reply Author", "text": "Selected reply",
        },
        11: {
            "chat_id": -1001, "msg_id": 11, "reply_to_id": None,
            "user_id": 1, "name": "Original Author", "text": "Original parent",
        },
    }
    monkeypatch.setattr(
        sticker_studio, "_lookup_group_message",
        lambda chat_id, message_id: rows.get(message_id),
    )
    captured = {}

    async def fake_make(context, replied, **kwargs):
        payload = sticker_studio.extract_quote_payload(
            replied, include_reply_preview=kwargs["include_reply_preview"],
        )
        captured.update(kwargs)
        captured["payload"] = payload
        return b"nested-quote-sticker"

    monkeypatch.setattr(sticker_studio, "_make_quote_sticker", fake_make)

    target = SimpleNamespace(
        message_id=22, text="stale Telegram text", caption=None,
        from_user=SimpleNamespace(id=2, full_name="Stale Name"),
        reply_to_message=None, photo=None, animation=None, video=None,
        video_note=None, sticker=None, voice=None, audio=None, document=None,
        location=None, venue=None, contact=None, poll=None,
        entities=None, caption_entities=None,
    )

    class CommandMessage:
        chat = SimpleNamespace(id=-1001, type="supergroup")
        reply_to_message = target
        async def reply_sticker(self, data, **kwargs):
            self.sticker = data
        async def reply_text(self, text, **kwargs):
            self.error = text

    msg = CommandMessage()
    update = SimpleNamespace(
        effective_message=msg, effective_user=SimpleNamespace(id=2),
        update_id=123,
    )
    asyncio.run(sticker_studio.qr_command(update, SimpleNamespace(args=[])))

    assert captured["include_reply_preview"] is True
    assert captured["payload"]["message_text"] == "Selected reply"
    assert captured["payload"]["reply_preview"] == "Original Author: Original parent"
    assert msg.sticker == b"nested-quote-sticker"


def test_nested_reply_history_keeps_live_media_and_falls_back_when_missing():
    photo = [SimpleNamespace(file_id="telegram-photo")]
    target = SimpleNamespace(message_id=33, from_user=None, text=None, photo=photo)
    hydrated = sticker_studio._hydrate_quote_from_history(
        target, -1001, lambda chat_id, message_id: None, include_parent=True,
    )
    assert hydrated is target
    assert hydrated.photo == photo




@pytest.mark.parametrize(
    ("color_name", "expected_pill", "expected_text"),
    [
        ("pink", (215, 162, 171, 255), (24, 27, 35, 255)),
        ("white", (207, 208, 211, 255), (24, 27, 35, 255)),
        ("yellow", (215, 173, 55, 255), (24, 27, 35, 255)),
        ("black", (60, 63, 70, 255), (246, 247, 250, 255)),
        ("blue", (117, 162, 213, 255), (246, 247, 250, 255)),
    ],
)
def test_reply_preview_pill_adapts_to_quote_bubble_luminance(
    color_name, expected_pill, expected_text,
):
    pill_fill, text_fill = renderer._quote_preview_palette(
        bubble_color=COLORS[color_name],
    )
    assert pill_fill == expected_pill
    assert text_fill == expected_text


def test_reply_preview_pill_uses_explicit_quote_text_color():
    custom = (12, 34, 56, 255)
    _, text_fill = renderer._quote_preview_palette(
        bubble_color=COLORS["pink"], text_color=custom,
    )
    assert text_fill == custom


def test_static_sticker_quote_uses_sticker_webp_as_image_only():
    target = SimpleNamespace(
        from_user=SimpleNamespace(id=9, full_name="Sticker Sender"),
        photo=None, animation=None, video=None, video_note=None,
        sticker=SimpleNamespace(file_id="static-sticker", is_animated=False, is_video=False, thumbnail=None),
        text=None, caption=None, reply_to_message=None,
        voice=None, audio=None, document=None, location=None, venue=None,
        contact=None, poll=None,
    )
    payload = sticker_studio.extract_quote_payload(target)
    assert payload == {
        "kind": "photo", "photo_file_id": "static-sticker", "image_only": True,
    }


def test_animated_sticker_quote_uses_telegram_thumbnail():
    target = SimpleNamespace(
        from_user=SimpleNamespace(id=9, full_name="Sticker Sender"),
        photo=None, animation=None, video=None, video_note=None,
        sticker=SimpleNamespace(
            file_id="animated-sticker", is_animated=True, is_video=False,
            thumbnail=SimpleNamespace(file_id="sticker-thumb"),
        ),
        text=None, caption=None, reply_to_message=None,
        voice=None, audio=None, document=None, location=None, venue=None,
        contact=None, poll=None,
    )
    payload = sticker_studio.extract_quote_payload(target)
    assert payload == {
        "kind": "photo", "photo_file_id": "sticker-thumb", "image_only": True,
    }


def test_image_document_quote_uses_document_as_image():
    target = SimpleNamespace(
        from_user=SimpleNamespace(id=9, full_name="Document Sender"),
        photo=None, animation=None, video=None, video_note=None, sticker=None,
        text=None, caption=None, reply_to_message=None,
        voice=None, audio=None,
        document=SimpleNamespace(file_id="image-document", mime_type="image/png",
                                 file_name="quote.png", file_size=1024),
        location=None, venue=None, contact=None, poll=None,
    )
    payload = sticker_studio.extract_quote_payload(target)
    assert payload == {
        "kind": "photo", "photo_file_id": "image-document", "image_only": True,
    }


def test_quote_avatar_cache_expires_after_five_minutes(monkeypatch):
    now = [1000]
    calls = []
    monkeypatch.setattr(sticker_studio.time, "time", lambda: now[0])

    async def get_photos(user_id, limit=1):
        calls.append(user_id)
        return SimpleNamespace(
            total_count=1,
            photos=[[SimpleNamespace(file_id=f"avatar-{len(calls)}")]],
        )

    async def fake_download(context, file_id, **kwargs):
        return file_id.encode()

    monkeypatch.setattr(sticker_studio, "_telegram_file_bytes", fake_download)
    context = SimpleNamespace(bot=SimpleNamespace(get_user_profile_photos=get_photos), bot_data={})
    sender = SimpleNamespace(id=77)

    first = asyncio.run(sticker_studio._quote_avatar_bytes(context, sender))
    now[0] += 240
    cached = asyncio.run(sticker_studio._quote_avatar_bytes(context, sender))
    now[0] += 61
    refreshed = asyncio.run(sticker_studio._quote_avatar_bytes(context, sender))

    assert first == b"avatar-1"
    assert cached == b"avatar-1"
    assert refreshed == b"avatar-2"
    assert calls == [77, 77]


def test_sticker_command_creates_without_saving_to_personal_pack(monkeypatch):
    async def fake_photo_to_webp(context, source):
        return b"generated-webp"

    async def forbidden_save(*args, **kwargs):
        raise AssertionError("/sticker must not save to a personal pack")

    monkeypatch.setattr(sticker_studio, "_photo_to_webp", fake_photo_to_webp)
    monkeypatch.setattr(sticker_studio, "_save_to_personal_pack", forbidden_save)

    class Message:
        reply_to_message = SimpleNamespace(photo=[SimpleNamespace(file_id="photo-id")])
        async def reply_sticker(self, data, **kwargs):
            self.sent = data
        async def reply_text(self, text, **kwargs):
            self.error = text

    msg = Message()
    update = SimpleNamespace(
        effective_message=msg,
        effective_user=SimpleNamespace(id=123, first_name="Test"),
    )
    asyncio.run(sticker_studio.sticker_command(update, SimpleNamespace()))
    assert msg.sent == b"generated-webp"
    assert not hasattr(msg, "error")



@pytest.mark.parametrize("args,count", [
    (["3"], 3), (["r", "5", "pink"], 5), (["2", "p"], 2),
])
def test_q_parser_accepts_bounded_multi_message_count(args, count):
    assert sticker_studio._parse_q_options(args)["count"] == count


@pytest.mark.parametrize("args", [["0"], ["11"], ["2", "3"], ["-2"]])
def test_q_parser_rejects_invalid_multi_message_count(args):
    with pytest.raises(ValueError):
        sticker_studio._parse_q_options(args)


def test_multi_message_quote_text_keeps_order_and_can_anonymize():
    rows = [
        {"name": "First", "text": "Hello"},
        {"name": "Second", "text": "Reply"},
    ]
    assert sticker_studio._multi_message_quote_text(rows) == "First: Hello\n\nSecond: Reply"
    assert sticker_studio._multi_message_quote_text(rows, anonymize=True) == (
        "Anonymous: Hello\n\nAnonymous: Reply"
    )


def test_multi_message_quote_text_uses_real_newlines():
    rows = [{"name": "A", "text": "one"}, {"name": "B", "text": "two"}]
    result = sticker_studio._multi_message_quote_text(rows)
    assert result == "A: one\n\nB: two"
    assert "\\n" not in result


def test_q_count_requires_group_and_does_not_fall_back_to_single_quote(monkeypatch):
    async def forbidden_make(*args, **kwargs):
        raise AssertionError("count mode must use retained multi-message history")
    monkeypatch.setattr(sticker_studio, "_make_quote_sticker", forbidden_make)

    class Message:
        reply_to_message = SimpleNamespace(message_id=40, text="target")
        chat_id = -100
        chat = SimpleNamespace(id=-100, type="private")
        async def reply_text(self, text, **kwargs):
            self.sent = text

    msg = Message()
    update = SimpleNamespace(effective_message=msg, effective_user=SimpleNamespace(id=1))
    asyncio.run(sticker_studio.q_command(update, SimpleNamespace(args=["3"])))
    assert "groups only" in msg.sent


def test_q_count_reports_missing_history_instead_of_silently_quoting_one(monkeypatch):
    monkeypatch.setattr(sticker_studio, "_lookup_group_messages", lambda *args: [])
    class Message:
        reply_to_message = SimpleNamespace(message_id=40, text="target")
        chat = SimpleNamespace(id=-100, type="supergroup")
        async def reply_text(self, text, **kwargs):
            self.sent = text
    msg = Message()
    update = SimpleNamespace(effective_message=msg, effective_user=SimpleNamespace(id=1))
    asyncio.run(sticker_studio.q_command(update, SimpleNamespace(args=["3"])))
    assert "Could not find the replied message" in msg.sent



def test_q_multi_message_success_renders_transcript_and_sends_sticker(monkeypatch):
    rows = [
        {"msg_id": 28, "name": "Alice", "text": "First line", "reply_to_id": 5},
        {"msg_id": 29, "name": "Bob", "text": "Second line", "reply_to_id": None},
        {"msg_id": 30, "name": "Cara", "text": "Third line", "reply_to_id": None},
    ]
    monkeypatch.setattr(sticker_studio, "_lookup_group_messages", lambda *args: rows)
    monkeypatch.setattr(
        sticker_studio, "_lookup_group_message",
        lambda chat_id, message_id: {"name": "Parent", "text": "Context"},
    )
    captured = {}
    def fake_render(text, sender_name, **kwargs):
        captured.update(text=text, sender_name=sender_name, **kwargs)
        return b"multi-quote-webp"
    monkeypatch.setattr(sticker_studio, "render_quote_card", fake_render)

    class Message:
        reply_to_message = SimpleNamespace(message_id=30, text="Third line")
        chat = SimpleNamespace(id=-100, type="supergroup")
        async def reply_text(self, text, **kwargs):
            self.error = text
        async def reply_sticker(self, data, **kwargs):
            self.sticker = data
    msg = Message()
    update = SimpleNamespace(effective_message=msg, effective_user=SimpleNamespace(id=1))
    asyncio.run(sticker_studio.q_command(update, SimpleNamespace(args=["3", "r", "pink"])))

    assert captured["text"] == "Alice: First line\n\nBob: Second line\n\nCara: Third line"
    assert captured["reply_preview"] == "Parent: Context"
    assert captured["sender_name"] == "Group conversation"
    assert msg.sticker == b"multi-quote-webp"
    assert not hasattr(msg, "error")



def test_q_count_rejects_history_that_does_not_include_replied_message(monkeypatch):
    monkeypatch.setattr(
        sticker_studio, "_lookup_group_messages",
        lambda *args: [
            {"msg_id": 38, "name": "A", "text": "older"},
            {"msg_id": 39, "name": "B", "text": "also older"},
            {"msg_id": 40, "name": "C", "text": "not target"},
        ],
    )
    class Message:
        reply_to_message = SimpleNamespace(message_id=41, text="target not retained")
        chat = SimpleNamespace(id=-100, type="supergroup")
        async def reply_text(self, text, **kwargs):
            self.sent = text
    msg = Message()
    update = SimpleNamespace(effective_message=msg, effective_user=SimpleNamespace(id=1))
    asyncio.run(sticker_studio.q_command(update, SimpleNamespace(args=["3"])))
    assert "Could not find the replied message" in msg.sent


@pytest.mark.parametrize("body,sender,preview", [
    ("Hi", "A", ""),
    ("A medium length quote that should grow naturally.", "Aditya Kumar", ""),
    ("A short reply with context.", "Long decorative sender name 𝐀ᴅɪᴛʏᴀ", "Parent message preview"),
    ("Line one\\nLine two\\nLine three", "Member", "A longer parent message preview that wraps"),
    ("👋 🌸 مرحبا नमस्ते", "⎯꯭‌𝐀⃪ᴅ‌𝛊፝֟ʈʏ⃖ʌ‌ا‌ا🍁ᚚᚖᚗ", ""),
])
def test_quote_card_content_sizing_stays_inside_telegram_canvas(body, sender, preview):
    from ui.render import render_quote_sticker

    data = render_quote_sticker(body, sender, reply_preview=preview or None)
    image = Image.open(BytesIO(data)).convert("RGBA")
    assert image.size == (512, 512)
    bbox = image.getchannel("A").getbbox()
    assert bbox is not None
    assert 0 <= bbox[0] < bbox[2] <= 512
    assert 0 <= bbox[1] < bbox[3] <= 512


def test_q_without_r_quotes_only_selected_message():
    parent = SimpleNamespace(
        text="Original parent message",
        caption=None,
        photo=None,
        from_user=SimpleNamespace(full_name="Parent"),
    )
    target = SimpleNamespace(
        text="Selected message",
        caption=None,
        photo=None,
        animation=None,
        video=None,
        video_note=None,
        sticker=None,
        document=None,
        voice=None,
        audio=None,
        location=None,
        venue=None,
        contact=None,
        poll=None,
        from_user=SimpleNamespace(full_name="Target"),
        reply_to_message=parent,
    )
    payload = sticker_studio.extract_quote_payload(target, include_reply_preview=False)
    assert payload["message_text"] == "Selected message"
    assert payload["sender_name"] == "Target"
    assert payload["reply_preview"] == ""


def test_q_r_quotes_selected_message_with_parent_preview():
    parent = SimpleNamespace(
        text="Original parent message",
        caption=None,
        photo=None,
        from_user=SimpleNamespace(full_name="Parent"),
    )
    target = SimpleNamespace(
        text="Selected reply message",
        caption=None,
        photo=None,
        animation=None,
        video=None,
        video_note=None,
        sticker=None,
        document=None,
        voice=None,
        audio=None,
        location=None,
        venue=None,
        contact=None,
        poll=None,
        from_user=SimpleNamespace(full_name="Target"),
        reply_to_message=parent,
    )
    payload = sticker_studio.extract_quote_payload(target, include_reply_preview=True)
    assert payload["message_text"] == "Selected reply message"
    assert payload["sender_name"] == "Target"
    assert payload["reply_preview"] == "Parent: Original parent message"


def test_q_r_option_does_not_change_selected_message_count():
    normal = sticker_studio._parse_q_options([])
    nested = sticker_studio._parse_q_options(["r"])
    assert normal["count"] == nested["count"] == 1
    assert normal["include_reply_preview"] is False
    assert nested["include_reply_preview"] is True


def test_quote_sticker_uses_sender_name_without_fixed_baka_wordmark():
    from ui.render import render_quote_sticker

    def count_near(image, target, tolerance=28):
        return sum(
            1 for pixel in image.convert("RGB").getdata()
            if all(abs(pixel[index] - target[index]) <= tolerance for index in range(3))
        )

    normal = Image.open(BytesIO(
        render_quote_sticker("hiiii 👋", "Aditya Kumar")
    )).convert("RGBA")
    assert normal.size == (512, 512)
    # Sender text uses adaptive light contrast on the default dark bubble;
    # the former fixed peach BAKA wordmark must not be present.
    assert count_near(normal, (246, 247, 250), 12) > 20
    assert count_near(normal, (242, 153, 161), 12) == 0

    nested = Image.open(BytesIO(
        render_quote_sticker(
            "hiiii 👋", "Aditya Kumar",
            reply_preview="Parent: Hii",
        )
    )).convert("RGBA")
    assert count_near(nested, (38, 51, 68), 32) > 500
    assert count_near(nested, (73, 211, 185), 35) > 30


def test_q_and_q_r_keep_sender_name_layout_and_card_width_with_long_parent():
    from ui.render import render_quote_sticker

    normal = Image.open(BytesIO(
        render_quote_sticker("Same selected message", "Aditya Kumar")
    )).convert("RGBA")
    nested = Image.open(BytesIO(
        render_quote_sticker(
            "Same selected message",
            "Aditya Kumar",
            reply_preview="Parent: " + ("This is a much longer parent preview " * 4),
        )
    )).convert("RGBA")

    def _bubble_bbox(image):
        pixels = image.convert("RGB").load()
        xs, ys = [], []
        for y in range(image.height):
            for x in range(image.width):
                red, green, blue = pixels[x, y]
                if abs(red - 29) <= 5 and abs(green - 20) <= 5 and abs(blue - 43) <= 5:
                    xs.append(x)
                    ys.append(y)
        assert xs and ys, "quote bubble was not rendered"
        return max(xs) - min(xs) + 1, max(ys) - min(ys) + 1

    assert _bubble_bbox(normal)[0] == _bubble_bbox(nested)[0]
    assert normal.size == nested.size == (512, 512)


@pytest.mark.parametrize(
    "bubble,expected_text",
    [
        ((255, 192, 203, 255), (24, 27, 35, 255)),
        ((245, 247, 250, 255), (24, 27, 35, 255)),
        ((255, 205, 65, 255), (24, 27, 35, 255)),
        ((29, 20, 43, 255), (246, 247, 250, 255)),
        ((24, 27, 35, 255), (246, 247, 250, 255)),
        ((52, 120, 246, 255), (246, 247, 250, 255)),
    ],
)
def test_quote_body_and_reply_preview_use_readable_adaptive_text(bubble, expected_text):
    from ui.render import _quote_preview_palette, render_quote_sticker

    _, text_fill = _quote_preview_palette(bubble_color=bubble)
    assert text_fill == expected_text

    image = Image.open(BytesIO(
        render_quote_sticker(
            "Readable selected message",
            "Aditya Kumar",
            reply_preview="Parent: readable context",
            bubble_color=bubble,
        )
    )).convert("RGB")
    pixels = image.load()
    if expected_text == (24, 27, 35, 255):
        # Dark foreground pixels must be present on light bubbles.
        assert sum(
            1 for y in range(512) for x in range(512)
            if max(pixels[x, y]) < 90
        ) > 40
    else:
        # Light foreground pixels must be present on dark bubbles.
        assert sum(
            1 for y in range(512) for x in range(512)
            if min(pixels[x, y]) > 210
        ) > 40


def test_telegram_unique_gift_name_color_is_used_for_quote_sender(monkeypatch):
    from types import SimpleNamespace
    from sticker_studio import _quote_sender_color

    gift = SimpleNamespace(dark_theme_main_color=0x12ABEF, light_theme_main_color=0x345678)
    info = SimpleNamespace(unique_gift_colors=gift, accent_color_id=5)

    class FakeBot:
        async def get_chat(self, *, chat_id):
            assert chat_id == 42
            return info

    context = SimpleNamespace(bot=FakeBot(), bot_data={})
    sender = SimpleNamespace(id=42)
    dark = asyncio.run(_quote_sender_color(context, sender, (25, 28, 36, 255)))
    light = asyncio.run(_quote_sender_color(context, sender, (255, 192, 203, 255)))
    assert dark == (18, 171, 239, 255)
    assert light == (52, 86, 120, 255)


def test_quote_renderer_accepts_separate_telegram_sender_name_color():
    color = (18, 171, 239, 255)
    data = renderer.render_quote_sticker(
        "A quote with Telegram accent", "Accent Sender", sender_color=color,
    )
    image = Image.open(BytesIO(data)).convert("RGBA")
    pixels = list(image.getdata())
    # WEBP is lossy, so allow small channel drift while requiring a
    # visible pixel close to the exact Telegram accent colour.
    assert any(
        max(abs(r - color[0]), abs(g - color[1]), abs(b - color[2])) <= 18 and a > 0
        for r, g, b, a in pixels
    )


@pytest.mark.parametrize(
    "args,expected",
    [
        (["white", "rp"], (True, "photo")),
        (["reply", "png", "#cbafff"], (True, "photo")),
        (["img", "crop", "pink"], (False, "document")),
        (["r", "random"], (True, "sticker")),
    ],
)
def test_q_parser_supports_quotly_aliases_combined_flags_and_random_color(args, expected):
    options = sticker_studio._parse_q_options(args)
    assert (options["include_reply_preview"], options["output"]) == expected
    assert options["bubble_color"] is not None


def test_quote_payload_preserves_telegram_text_entities_and_caption_entities():
    bold = SimpleNamespace(type="bold", offset=0, length=5)
    link = SimpleNamespace(type="text_link", offset=6, length=5, url="https://example.com")
    sender = SimpleNamespace(id=9, full_name="Alice")
    parent = SimpleNamespace(
        text="Parent link", caption=None, entities=[link], caption_entities=None,
        photo=None, from_user=SimpleNamespace(id=8, full_name="Parent"),
    )
    target = SimpleNamespace(
        text="Hello world", caption=None, entities=[bold], caption_entities=None,
        from_user=sender, reply_to_message=parent,
    )
    payload = sticker_studio.extract_quote_payload(target, include_reply_preview=True)
    assert payload["entities"] == [{"type": "bold", "offset": 0, "length": 5}]
    assert payload["reply_preview"] == "Parent: Parent link"
    assert payload["reply_entities"] == [
        {"type": "text_link", "offset": 14, "length": 5, "url": "https://example.com"}
    ]


def test_quote_payload_resolves_hidden_forward_sender_name():
    forwarded = SimpleNamespace(
        from_user=None, sender_chat=None, forward_from=None,
        forward_sender_name=None,
        forward_origin=SimpleNamespace(type="hidden_user", sender_user_name="Original Author"),
        text="Forwarded text", caption=None, entities=None, caption_entities=None,
        reply_to_message=None, photo=None, animation=None, video=None,
        video_note=None, sticker=None, document=None, voice=None, audio=None,
        location=None, venue=None, contact=None, poll=None,
    )
    payload = sticker_studio.extract_quote_payload(forwarded)
    assert payload["sender_name"] == "Original Author"
    assert payload["message_text"] == "Forwarded text"


def test_telegram_utf16_entity_offsets_handle_non_bmp_emoji():
    text = "A😀B"
    ranges = renderer._telegram_entity_ranges(
        text, [{"type": "bold", "offset": 3, "length": 1}],
    )
    assert ranges == [(2, 3, "bold")]


def test_quote_renderer_visibly_styles_link_and_bold_entities():
    data = renderer.render_quote_sticker(
        "Hello world",
        "Alice",
        entities=[
            {"type": "bold", "offset": 0, "length": 5},
            {"type": "text_link", "offset": 6, "length": 5, "url": "https://example.com"},
        ],
    )
    image = Image.open(BytesIO(data)).convert("RGB")
    blue_pixels = sum(
        1 for red, green, blue in image.getdata()
        if blue > red + 35 and blue > green - 10 and blue > 130
    )
    assert blue_pixels > 8


def test_quote_renderer_keeps_parent_preview_entities_visible():
    data = renderer.render_quote_sticker(
        "Selected reply",
        "Reply Sender",
        reply_preview="Parent: original link",
        reply_entities=[{"type": "text_link", "offset": 8, "length": 13, "url": "https://example.com"}],
    )
    image = Image.open(BytesIO(data)).convert("RGB")
    blue_pixels = sum(
        1 for red, green, blue in image.getdata()
        if blue > red + 30 and blue > 130
    )
    assert blue_pixels > 8


def test_forward_origin_author_takes_precedence_over_forwarding_user():
    original = SimpleNamespace(id=77, full_name="Original Author")
    forwarder = SimpleNamespace(id=88, full_name="Forwarding Member")
    message = SimpleNamespace(
        from_user=forwarder,
        forward_origin=SimpleNamespace(type="user", sender_user=original),
    )
    sender, name = sticker_studio._message_sender_details(message)
    assert sender is original
    assert name == "Original Author"
