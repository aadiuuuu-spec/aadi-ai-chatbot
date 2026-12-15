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


def test_exact_name_preview_variants_and_codepoint_font_audit():
    """Build reviewable PNGs for the exact decorative name and all /q variants."""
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
            "bubble_color": (239, 105, 170, 255),
        },
        "q-blue.png": {
            "text": "Quote sticker preview — /q blue",
            "bubble_color": (52, 120, 246, 255),
        },
    }
    for filename, options in variants.items():
        rendered = renderer.render_quote_sticker(
            options.pop("text"),
            sender_name=name,
            **options,
        )
        with Image.open(io.BytesIO(rendered)) as source:
            source.load()
            assert source.size == (512, 512)
            source.convert("RGBA").save(output_dir / filename, format="PNG", optimize=True)

    # Report one explicit entry for every code point (including join controls).
    # The same script-font selector used by the renderer determines font files.
    cache = {}
    font_paths = {
        str(renderer.LATIN_FONT): renderer.LATIN_FONT.name,
        str(renderer.DEVANAGARI_FONT): renderer.DEVANAGARI_FONT.name,
        str(renderer.MEETEI_MAYEK_FONT): renderer.MEETEI_MAYEK_FONT.name,
        str(renderer.ETHIOPIC_FONT): renderer.ETHIOPIC_FONT.name,
        str(renderer.HEBREW_FONT): renderer.HEBREW_FONT.name,
        str(renderer.ARABIC_FONT): renderer.ARABIC_FONT.name,
        str(renderer.OGHAM_FONT): renderer.OGHAM_FONT.name,
        str(renderer.MATH_FONT): renderer.MATH_FONT.name,
    }
    lines = ["Code point | Character | Unicode name | Font / asset"]
    for char in name:
        cp = f"U+{ord(char):04X}"
        category = unicodedata.category(char)
        if char.isspace() or category == "Cf":
            font_name = "MISSING (space/control; layout-only)"
        elif ord(char) >= 0x1F000:
            asset = renderer.EMOJI_DIR / f"{ord(char):x}.png"
            font_name = f"assets/emoji/{asset.name}" if asset.is_file() else "MISSING"
        else:
            font = renderer._script_font(char, 25, cache)
            path = getattr(font, "path", None)
            font_name = font_paths.get(str(path), "MISSING") if path else "MISSING"
            if font_name != "MISSING" and not Path(path).is_file():
                font_name = "MISSING"
        unicode_name = unicodedata.name(char, "<unnamed>")
        lines.append(f"{cp} | {char} | {unicode_name} | {font_name}")
    (output_dir / "codepoint-font-audit.txt").write_text("\\n".join(lines) + "\\n", encoding="utf-8")
