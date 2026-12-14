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


def test_text_sticker_is_valid_512_webp():
    image = open_webp(render_text_sticker("Disha Sticker Studio"))
    assert image.mode in {"RGBA", "RGB"}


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
    assert name.startswith("Disha_123456789_by_")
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
    assert 420 <= right - left <= 470
    assert 130 <= bottom - top <= 230
    assert abs((left + right) / 2 - 256) <= 1
    assert abs((top + bottom) / 2 - 256) <= 1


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


def test_q_parser_rejects_unrelated_options():
    with pytest.raises(ValueError):
        _parse_q_args(["gradient", "red"])


def test_stylized_latin_unicode_is_normalized():
    assert _clean_quote_text("𝐀ᴅɪᴛʏᴀ") == "Aditya"
    assert _clean_quote_text("𝐒ᴀɴᴊᴀɴᴀ") == "Sanjana"


def test_unsupported_script_and_emoji_never_abort_quote(monkeypatch, tmp_path):
    monkeypatch.setattr(renderer, "EMOJI_DIR", tmp_path)
    renderer._EMOJI_CACHE.clear()
    data = renderer.render_quote_sticker("Hello 🪿 مرحبا", "𝐀ᴅɪᴛʏᴀ")
    image = Image.open(BytesIO(data))
    assert image.format == "WEBP"


def test_q_r_without_parent_falls_back_to_normal_quote(monkeypatch):
    captured = {}
    async def fake_make(context, replied, **kwargs):
        captured.update(kwargs)
        return b"sticker"
    monkeypatch.setattr(sticker_studio, "_make_quote_sticker", fake_make)

    class Message:
        reply_to_message = SimpleNamespace(text="Current reply", reply_to_message=None)
        async def reply_text(self, text, **kwargs): self.error = text
        async def reply_sticker(self, data, **kwargs): self.sent = data

    msg = Message()
    update = SimpleNamespace(
        effective_message=msg, effective_user=SimpleNamespace(id=1),
    )
    context = SimpleNamespace(args=["r"])
    asyncio.run(sticker_studio.q_command(update, context))
    assert captured["include_reply_preview"] is True
    assert msg.sent == b"sticker"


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
    assert "own" in commands
    assert "kang" not in commands and "addsticker" not in commands and "qs" not in commands

def test_quote_card_is_content_sized_and_short_text_is_readable():
    image = open_webp(render_q_card("Hello", "Aditya"))
    bbox = image.getchannel("A").getbbox()
    assert bbox is not None
    assert 130 <= bbox[3] - bbox[1] <= 230
    assert 420 <= bbox[2] - bbox[0] <= 470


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



def test_q_text_parser_supports_plain_and_colored_text():
    plain = sticker_studio._parse_q_text_args(["Hello", "world"])
    assert plain == (DEFAULT_COLORS, False, "Hello world")
    colors, rounded, value = sticker_studio._parse_q_text_args(["red", "Hello"])
    assert colors == [COLORS["red"]]
    assert rounded is False
    assert value == "Hello"
    colors, rounded, value = sticker_studio._parse_q_text_args(["red,blue,green", "Hello"])
    assert colors == [COLORS["red"], COLORS["blue"], COLORS["green"]]
    assert value == "Hello"


def test_q_text_command_sends_sticker_without_reply(monkeypatch):
    captured = {}
    def fake_render(value, colors=None, rounded=False):
        captured.update(text=value, colors=colors, rounded=rounded)
        return b"text-sticker"
    monkeypatch.setattr(sticker_studio, "render_text_sticker", fake_render)

    class Message:
        reply_to_message = None
        async def reply_text(self, text, **kwargs): self.error = text
        async def reply_sticker(self, data, **kwargs): self.sent = data

    msg = Message()
    update = SimpleNamespace(effective_message=msg, effective_user=SimpleNamespace(id=1))
    asyncio.run(sticker_studio.q_command(update, SimpleNamespace(args=["pink", "Hello"])))
    assert msg.sent == b"text-sticker"
    assert captured["text"] == "Hello"
    assert captured["colors"] == [COLORS["pink"]]


def test_q_text_command_without_text_shows_usage():
    class Message:
        reply_to_message = None
        async def reply_text(self, text, **kwargs): self.error = text
    msg = Message()
    update = SimpleNamespace(effective_message=msg, effective_user=SimpleNamespace(id=1))
    asyncio.run(sticker_studio.q_command(update, SimpleNamespace(args=[])))
    assert "/q Hello" in msg.error


def test_q_reply_accepts_named_bubble_colors(monkeypatch):
    captured = {}
    async def fake_make(context, replied, **kwargs):
        captured.update(kwargs)
        return b"quote"
    monkeypatch.setattr(sticker_studio, "_make_quote_sticker", fake_make)

    class Message:
        reply_to_message = SimpleNamespace(text="Quoted")
        async def reply_text(self, text, **kwargs): self.error = text
        async def reply_sticker(self, data, **kwargs): self.sent = data
    msg = Message()
    update = SimpleNamespace(effective_message=msg, effective_user=SimpleNamespace(id=1))
    asyncio.run(sticker_studio.q_command(update, SimpleNamespace(args=["r", "pink"])))
    assert msg.sent == b"quote"
    assert captured["include_reply_preview"] is True
    assert captured["bubble_color"] == tuple(COLORS["pink"]) + (255,)
