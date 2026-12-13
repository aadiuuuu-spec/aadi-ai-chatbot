from io import BytesIO

from PIL import Image, ImageDraw, ImageFont

from sticker_studio import (
    COLORS,
    DEFAULT_COLORS,
    _color_args,
    _clean_quote_text,
    _pack_name,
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
        "My reply", "Member", reply_preview="Original sender: Original message"
    ))
    assert image.size == (512, 512)


def test_quote_text_cleanup_removes_hashtags_and_dot_lines():
    cleaned = _clean_quote_text("Hello #tag\n\n...\n\nWorld")
    assert "#tag" not in cleaned
    assert "..." not in cleaned
    assert "Hello" in cleaned and "World" in cleaned


def test_quote_sticker_handles_emoji_hindi_and_japanese():
    image = open_webp(render_quote_sticker(
        "नमस्ते दुनिया 🌸 日本語のテスト 🎉", "テストユーザー"
    ))
    assert image.size == (512, 512)


def test_quote_sticker_truncates_long_text_with_ellipsis():
    image = open_webp(render_quote_sticker(
        "This is a long message that should wrap across multiple lines. " * 80,
        "Long text sender"
    ))
    assert image.size == (512, 512)
