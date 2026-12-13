from io import BytesIO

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
    assert right - left == 391
    assert 164 <= bottom - top <= 200
    assert abs((left + right) / 2 - 256) <= 1
    assert abs((top + bottom) / 2 - 256) <= 1


def test_quote_sticker_long_text_stays_inside_canvas():
    image = open_webp(render_quote_sticker("This is a longer quoted message. " * 40, "Long Name"))
    bbox = image.getchannel("A").getbbox()
    assert bbox is not None
    left, top, right, bottom = bbox
    assert left >= 0 and top >= 0
    assert right <= 512 and bottom <= 512
    assert bottom - top <= 410


def test_pack_confirmation_distinguishes_creation_from_addition():
    created = _pack_success_text({"created": True, "count": 1, "url": "https://t.me/addstickers/example"})
    added = _pack_success_text({"created": False, "count": 4, "url": "https://t.me/addstickers/example"})
    assert "New Static pack #1 created" in created
    assert "2-3 mins" in created
    assert "4 stickers" in added
    assert "New Static pack" not in added
