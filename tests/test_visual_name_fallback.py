"""Regression tests for Unicode name rendering in SAM's bitmap cards."""

import pytest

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

    rows = {
        10: {
            "chat_id": -100123, "msg_id": 10, "reply_to_id": 9,
            "user_id": 42, "name": "Anonymous Admin", "text": "quoted text",
        },
        9: {
            "chat_id": -100123, "msg_id": 9, "reply_to_id": None,
            "user_id": 7, "name": "Original Sender", "text": "original parent",
        },
    }
    monkeypatch.setattr(
        sticker_studio, "_lookup_group_message",
        lambda chat_id, message_id: rows.get(message_id),
    )

    async def fake_make(context, replied, **kwargs):
        assert replied.text == "quoted text"
        assert kwargs["include_reply_preview"] is True
        assert replied.reply_to_message.text == "original parent"
        return b"generated-sticker"

    monkeypatch.setattr(sticker_studio, "_make_quote_sticker", fake_make)
    target = SimpleNamespace(message_id=10, text="quoted text", reply_to_message=None)

    class Message:
        chat = SimpleNamespace(id=-100123, type="supergroup")
        reply_to_message = target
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


DECORATIVE_TEST_NAME = "⎯꯭‌𝐀⃪ᴅ‌𝛊፝֟ʈʏ⃖ʌ‌ا‌ا🍁ᚚᚖᚗ"


def test_decorative_name_required_fonts_are_bundled_and_cover_letters():
    required = {
        "⎯": renderer.MATH_FONT,
        "꯭": renderer.MEETEI_MAYEK_FONT,
        "𝐀": renderer.MATH_FONT,
        "ᴅ": renderer.LATIN_FONT,
        "𝛊": renderer.MATH_FONT,
        "፝": renderer.ETHIOPIC_FONT,
        "֟": renderer.HEBREW_FONT,
        "ʈ": renderer.LATIN_FONT,
        "ʏ": renderer.LATIN_FONT,
        "ʌ": renderer.LATIN_FONT,
        "ا": renderer.ARABIC_FONT,
        "ᚚ": renderer.OGHAM_FONT,
        "ᚖ": renderer.OGHAM_FONT,
        "ᚗ": renderer.OGHAM_FONT,
    }
    cache = {}
    for char, path in required.items():
        assert path.is_file(), f"Missing bundled font: {path.name}"
        font = renderer._script_font(char, 30, cache)
        assert renderer._font_has_glyph(font, char), (
            f"{path.name} did not render U+{ord(char):04X}"
        )


def test_decorative_name_uses_ltr_direction_when_latin_is_dominant():
    assert renderer._display_name_uses_ltr(DECORATIVE_TEST_NAME) is True


def test_decorative_name_with_cross_script_marks_renders_to_webp():
    import io
    from PIL import Image

    rendered = renderer.render_quote_sticker(
        "Unicode name regression test",
        sender_name=DECORATIVE_TEST_NAME,
    )
    from pathlib import Path
    preview_dir = Path("artifacts")
    preview_dir.mkdir(exist_ok=True)
    (preview_dir / "decorative-name-render.webp").write_bytes(rendered)
    (preview_dir / "out_name.webp").write_bytes(rendered)
    with Image.open(io.BytesIO(rendered)) as result:
        assert result.format == "WEBP"
        assert result.size == (512, 512)
        result.load()


def test_name_fallback_preserves_join_controls():
    font = renderer._load_font(renderer.LATIN_FONT, 28)
    assert renderer._font_safe_cluster("\u200c", font) == "\u200c"
    assert renderer._font_safe_cluster("\u200d", font) == "\u200d"


def test_decorative_name_combining_marks_stay_with_their_bases():
    clusters = renderer._clusters(DECORATIVE_TEST_NAME)
    assert clusters[0].startswith("⎯")
    assert "꯭" in clusters[0]
    assert any(cluster.startswith("𝛊") and "፝" in cluster and "֟" in cluster for cluster in clusters)
    assert any(cluster.startswith("ʏ") and "⃖" in cluster for cluster in clusters)


def test_ltr_sender_name_wrapping_does_not_apply_bidi_reordering(monkeypatch):
    observed = []
    original = renderer._line_width

    def capture(clusters, size, cache, *, bidi=True):
        observed.append(bidi)
        return original(clusters, size, cache, bidi=bidi)

    monkeypatch.setattr(renderer, "_line_width", capture)
    renderer._wrap_rich(DECORATIVE_TEST_NAME, 24, 360, {}, bidi=False)
    assert observed
    assert not any(observed)


def _font_supports_codepoint(font, char):
    """Detect a real combining mark by comparing it attached to a dotted circle."""
    import unicodedata
    if unicodedata.category(char) in {"Mn", "Mc", "Me"}:
        actual = bytes(font.getmask("◌" + char))
        missing = bytes(font.getmask("◌" + "\\U0010FFFF"))
        return bool(actual) and actual != missing
    return renderer._font_has_glyph(font, char)


def test_exact_name_preview_variants_and_codepoint_font_audit():
    """Build four reviewable PNGs and an explicit per-codepoint font audit."""
    import io
    import unicodedata
    from pathlib import Path
    from PIL import Image

    name = DECORATIVE_TEST_NAME
    output_dir = Path("artifacts")
    output_dir.mkdir(exist_ok=True)
    variants = {
        "q-normal.png": {
            "text": "Quote sticker preview — normal /q",
        },
        "q-reply.png": {
            "text": "Quote sticker preview — /q r nested reply",
            "reply_preview": "Parent Sender: This is the original parent message.",
        },
        "q-pink.png": {
            "text": "Quote sticker preview — /q pink",
            "bubble_color": (255, 192, 203, 255),
        },
        "q-blue.png": {
            "text": "Quote sticker preview — /q blue",
            "bubble_color": (52, 120, 246, 255),
        },
    }
    for filename, options in variants.items():
        rendered = renderer.render_quote_sticker(
            options["text"],
            sender_name=name,
            reply_preview=options.get("reply_preview", ""),
            bubble_color=options.get("bubble_color"),
        )
        with Image.open(io.BytesIO(rendered)) as source:
            source.load()
            assert source.size == (512, 512)
            source.convert("RGBA").save(output_dir / filename, format="PNG", optimize=True)

    # Every code point receives an explicit font filename or a visible MISSING label.
    cache = {}
    path_by_font = {
        str(path): path.name for path in (
            renderer.LATIN_FONT, renderer.DEVANAGARI_FONT,
            renderer.MEETEI_MAYEK_FONT, renderer.ETHIOPIC_FONT,
            renderer.HEBREW_FONT, renderer.ARABIC_FONT,
            renderer.OGHAM_FONT, renderer.MATH_FONT,
        )
    }
    lines = ["Code point | Character | Unicode name | Font filename / status"]
    missing = []
    for char in name:
        cp = f"U+{ord(char):04X}"
        category = unicodedata.category(char)
        if category == "Cf":
            font_name = "MISSING (format control; intentionally non-rendering)"
        elif ord(char) >= 0x1F000:
            emoji_path = renderer.EMOJI_DIR / f"{ord(char):x}.png"
            font_name = f"assets/emoji/{emoji_path.name}" if emoji_path.is_file() else "MISSING"
        else:
            font = renderer._script_font(char, 25, cache)
            path = getattr(font, "path", None)
            font_name = path_by_font.get(str(path), "MISSING") if path else "MISSING"
            if not path or not Path(path).is_file() or not _font_supports_codepoint(font, char):
                font_name = "MISSING"
        lines.append(
            f"{cp} | {char} | {unicodedata.name(char, '<unnamed>')} | {font_name}"
        )
        if (font_name == "MISSING" or font_name.startswith("MISSING ")) and category != "Cf":
            missing.append(cp)
    # Per-grapheme diagnostics: code points, chosen font filename, and cmap result.
    diagnostic_lines = ["Cluster | Code points | Selected font | _font_has_glyph"]
    diagnostic_cache = {}
    for cluster in renderer._clusters(name):
        selected = renderer._script_font(cluster, 25, diagnostic_cache)
        path = getattr(selected, "path", None)
        filename = Path(path).name if path else "<embedded>"
        cps = " ".join(f"U+{ord(ch):04X}" for ch in cluster)
        diagnostic_lines.append(
            f"{cluster} | {cps} | {filename} | {renderer._font_has_glyph(selected, cluster)}"
        )
    (output_dir / "cluster-font-diagnostics.txt").write_text(
        "\n".join(diagnostic_lines) + "\n", encoding="utf-8"
    )

    (output_dir / "codepoint-font-audit.txt").write_text(
        "\n".join(lines) + "\n", encoding="utf-8"
    )
    assert not missing, "Missing glyph/font coverage: " + ", ".join(missing)


def test_combining_marks_are_checked_from_opentype_cmap():
    import unicodedata
    fonts = {
        "꯭": renderer.MEETEI_MAYEK_FONT,
        "፝": renderer.ETHIOPIC_FONT,
        "֟": renderer.HEBREW_FONT,
        "⃖": renderer.MATH_FONT,
    }
    for mark, path in fonts.items():
        assert unicodedata.category(mark) in {"Mn", "Me"}
        font = renderer._load_font(path, 28)
        assert renderer._font_has_glyph(font, mark), f"{path.name} lacks U+{ord(mark):04X}"


def test_rendered_png_has_no_notdef_mapped_grapheme():
    """The full PNG renders, and cross-script marks have real drawable glyphs."""
    import io
    import unicodedata
    from PIL import Image, ImageChops, ImageDraw

    rendered = renderer.render_quote_sticker(
        "PNG notdef regression",
        sender_name=DECORATIVE_TEST_NAME,
    )
    with Image.open(io.BytesIO(rendered)) as image:
        image.load()
        assert image.format == "WEBP"
        assert image.size == (512, 512)
        assert image.getbbox() is not None

    cache = {}
    marked_clusters = 0
    for cluster in renderer._clusters(DECORATIVE_TEST_NAME):
        marks = [ch for ch in cluster if unicodedata.category(ch) in {"Mn", "Mc", "Me"}]
        if not marks:
            continue
        base = "".join(
            ch for ch in cluster
            if unicodedata.category(ch) not in {"Mn", "Mc", "Me", "Cf"}
            and ch not in ("\\ufe0e", "\\ufe0f", "\\u200d")
        )
        base_font = renderer._script_font(base, 25, cache)
        assert base and renderer._font_has_glyph(base_font, base), (
            "Missing base glyph: " + " ".join(f"U+{ord(ch):04X}" for ch in cluster)
        )
        for mark in marks:
            mark_font = renderer._script_font(mark, 25, cache)
            assert renderer._font_has_glyph(mark_font, mark), (
                f"Missing combining glyph U+{ord(mark):04X} in "
                + str(getattr(mark_font, "path", "<embedded>"))
            )

        # Prove the mixed-font path paints pixels in addition to the base;
        # cmap coverage alone cannot detect a blank combining glyph.
        base_only = Image.new("RGBA", (160, 100), (0, 0, 0, 0))
        mixed = Image.new("RGBA", (160, 100), (0, 0, 0, 0))
        ImageDraw.Draw(base_only).text((40, 40), base, font=base_font, fill=(255, 255, 255, 255))
        result = renderer._draw_mixed_mark_cluster(
            ImageDraw.Draw(mixed), (40, 40), cluster, 25,
            (255, 255, 255, 255), cache,
        )
        assert result is not None
        delta = ImageChops.difference(mixed, base_only)
        assert delta.getbbox() is not None, (
            "Combining mark produced no visible pixels: "
            + " ".join(f"U+{ord(ch):04X}" for ch in cluster)
        )
        marked_clusters += 1
    assert marked_clusters >= 3



def test_plain_latin_names_render_every_letter_with_visible_pixels():
    """Catch clipped/missing letters in ordinary names, including the lowercase t."""
    import io
    from pathlib import Path
    from PIL import Image, ImageDraw

    names = ("Aditya Kumar", "Tom Test", "Hello World")
    output_dir = Path("artifacts")
    output_dir.mkdir(exist_ok=True)

    for name in names:
        cache = {}
        for char in name:
            if char.isspace():
                continue
            glyph = Image.new("RGBA", (96, 72), (0, 0, 0, 0))
            renderer._draw_rich_line(
                ImageDraw.Draw(glyph), (12, 10), char, 32,
                (255, 255, 255, 255), cache, glyph,
            )
            assert glyph.getchannel("A").getbbox() is not None, (
                f"Letter {char!r} in {name!r} produced no visible pixels"
            )

        rendered = renderer.render_quote_sticker("Hello", sender_name=name)
        with Image.open(io.BytesIO(rendered)) as source:
            source.load()
            assert source.size == (512, 512)
            png_name = "plain-name-" + name.lower().replace(" ", "-") + ".png"
            source.convert("RGBA").save(output_dir / png_name, format="PNG", optimize=True)
            assert source.getchannel("A").getbbox() is not None

    # The exact reported regression gets its own easy-to-review preview.
    assert (output_dir / "plain-name-aditya-kumar.png").is_file()


def test_light_bubble_uses_dark_text_for_name_body_and_reply_preview(monkeypatch):
    """Pink/light bubbles must keep every text layer readable."""
    calls = []
    original = renderer._draw_rich_line

    def capture(draw, xy, text, size, fill, cache, layer, **kwargs):
        calls.append((text, fill))
        return original(draw, xy, text, size, fill, cache, layer, **kwargs)

    monkeypatch.setattr(renderer, "_draw_rich_line", capture)
    renderer.render_quote_sticker(
        "Hello body",
        sender_name="Aditya Kumar",
        reply_preview="Parent Name: Hii",
        bubble_color=(255, 192, 203, 255),
    )
    assert calls
    assert all(fill == (24, 27, 35, 255) for _, fill in calls)


def test_dark_bubble_keeps_primary_and_reply_preview_text_colors(monkeypatch):
    calls = []
    original = renderer._draw_rich_line

    def capture(draw, xy, text, size, fill, cache, layer, **kwargs):
        calls.append(fill)
        return original(draw, xy, text, size, fill, cache, layer, **kwargs)

    monkeypatch.setattr(renderer, "_draw_rich_line", capture)
    renderer.render_quote_sticker(
        "Hello body",
        sender_name="Aditya Kumar",
        reply_preview="Parent Name: Hii",
        bubble_color=(52, 120, 246, 255),
    )
    assert renderer.TEXT_PRIMARY in calls
    assert (190, 198, 211, 255) in calls


def test_avatar_initial_skips_leading_symbols(monkeypatch):
    observed = []
    original = renderer.normalize_and_shape_text

    def capture(value):
        observed.append(value)
        return original(value)

    monkeypatch.setattr(renderer, "normalize_and_shape_text", capture)
    renderer.render_quote_sticker("Hello", sender_name="—⎯ Aadi")
    assert "A" in observed



def test_sticker_studio_pink_is_standard_light_pink():
    import sticker_studio

    assert sticker_studio.COLORS["pink"] == (255, 192, 203)


def _assert_dark_text_pixels(image, *, crop=None):
    from PIL import Image
    image = image.convert("RGBA")
    if crop:
        image = image.crop(crop)
    pixels = list(image.getdata())
    dark = sum(1 for r, g, b, a in pixels if a > 180 and r < 90 and g < 90 and b < 105)
    near_white = sum(1 for r, g, b, a in pixels if a > 180 and r > 235 and g > 235 and b > 235)
    assert dark > 80, f"Expected dark text pixels, found {dark}"
    assert near_white == 0, f"Found {near_white} white text-like pixels"


def test_q_pink_command_png_uses_dark_text_pixels():
    """Exercise the no-reply /q pink renderer, not only its color helper."""
    import io
    from pathlib import Path
    from PIL import Image
    import sticker_studio

    pink = sticker_studio.COLORS["pink"]
    rendered = sticker_studio.render_text_sticker(
        "Pink command text", colors=[pink],
    )
    with Image.open(io.BytesIO(rendered)) as source:
        source.load()
        png = source.convert("RGBA")
    Path("artifacts").mkdir(exist_ok=True)
    png.save("artifacts/q-pink-command.png")
    _assert_dark_text_pixels(png)


def test_q_r_pink_command_png_uses_dark_text_pixels():
    """Exercise the replied-message /q r pink quote renderer."""
    import io
    from pathlib import Path
    from PIL import Image

    rendered = renderer.render_quote_sticker(
        "Pink reply quote",
        sender_name="Aditya Kumar",
        reply_preview="Parent: Original message",
        bubble_color=(255, 192, 203, 255),
    )
    with Image.open(io.BytesIO(rendered)) as source:
        source.load()
        png = source.convert("RGBA")
    Path("artifacts").mkdir(exist_ok=True)
    png.save("artifacts/q-r-pink-command.png")
    # Exclude the overlapping avatar at the far left; inspect text-bearing
    # bubble pixels only.
    _assert_dark_text_pixels(png, crop=(125, 40, 470, 470))


def test_quote_luminance_accepts_rgb_and_rgba():
    assert renderer._color_luminance((255, 192, 203)) > 160
    assert renderer._color_luminance((255, 192, 203, 255)) > 160
    assert renderer._color_luminance((52, 120, 246)) < 160

@pytest.mark.parametrize("color_name", ["pink", "white", "yellow", "black", "blue"])
def test_avatar_bounding_box_is_outside_bubble_for_every_quote_color(color_name):
    """Avatar and bubble boxes have an 8px gap, aligned bottoms and safe margins."""
    bubble_color = {
        "pink": (255, 192, 203, 255),
        "white": (255, 255, 255, 255),
        "yellow": (255, 204, 51, 255),
        "black": (24, 27, 35, 255),
        "blue": (52, 120, 246, 255),
    }[color_name]
    bubble_box, avatar_box = renderer._quote_card_geometry(416, 220)

    assert avatar_box[2] <= bubble_box[0]
    assert bubble_box[0] - avatar_box[2] >= 8
    assert avatar_box[3] == bubble_box[3]
    assert avatar_box[0] >= 12
    assert bubble_box[2] <= 500

    # Both /q r and plain /q share render_quote_sticker's avatar placement.
    from PIL import Image
    import io
    reply = renderer.render_quote_sticker(
        "Reply quote", sender_name="Sam", reply_preview="Parent: Original",
        bubble_color=bubble_color,
    )
    plain = renderer.render_text_sticker(
        "Plain quote", colors=[bubble_color[:3]], sender_name="Sam",
    )
    for payload in (reply, plain):
        with Image.open(io.BytesIO(payload)) as rendered:
            assert rendered.size == (512, 512)
            rendered.load()

