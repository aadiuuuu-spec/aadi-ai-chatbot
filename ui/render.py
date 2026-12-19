"""Bundled-font Pillow renderer for Sam quote stickers.

Font files are expected in assets/fonts; rendering never searches host system fonts.
"""
import io
import logging
import re
import unicodedata
from pathlib import Path

from fontTools.ttLib import TTFont

from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageOps, features

try:
    import arabic_reshaper
    from bidi.algorithm import get_display as _bidi_get_display
except ImportError:
    arabic_reshaper = None
    _bidi_get_display = None

from ui.theme import (
    AVATAR_FALLBACK, CARD_BOX, CARD_RADIUS, DARK_BUBBLE, DEFAULT_GRADIENT,
    MAX_QUOTE_CHARS, MAX_QUOTE_LINES, MAX_STICKER_BYTES, MIN_QUOTE_FONT_SIZE,
    MAX_QUOTE_FONT_SIZE, REPLY_BUBBLE, TEXT_MUTED, TEXT_PRIMARY, SOLID_COLORS,
)

log = logging.getLogger("sam.stickers.renderer")
FONT_DIR = Path(__file__).resolve().parents[1] / "assets" / "fonts"
LATIN_FONT = FONT_DIR / "NotoSans-Regular.ttf"
DEVANAGARI_FONT = FONT_DIR / "NotoSansDevanagari-Regular.ttf"
MEETEI_MAYEK_FONT = FONT_DIR / "NotoSansMeeteiMayek-Regular.ttf"
ETHIOPIC_FONT = FONT_DIR / "NotoSansEthiopic-Regular.ttf"
HEBREW_FONT = FONT_DIR / "NotoSansHebrew-Regular.ttf"
ARABIC_FONT = FONT_DIR / "NotoSansArabic-Regular.ttf"
OGHAM_FONT = FONT_DIR / "NotoSansOgham-Regular.ttf"
MATH_FONT = FONT_DIR / "NotoSansMath-Regular.ttf"
UNICODE_FALLBACK_FONT = LATIN_FONT
EMOJI_DIR = Path(__file__).resolve().parents[1] / "assets" / "emoji"
_EMOJI_CACHE = {}
_FONT_CMAP_CACHE = {}
_RAQM_WARNING_EMITTED = False


class MissingGlyphError(ValueError):
    """Raised when a bundled font cannot represent a requested glyph."""


def _load_font(path, size, *, embedded_color=False):
    """Load a bundled font, with Pillow's embedded Latin font as a safe fallback.

    A missing Latin font must not disable quote stickers; emoji are rendered
    from their own bundled PNG assets. Unsupported scripts use glyph fallback.
    """
    if not path.is_file():
        # Serverless deployments may omit optional script fonts. Keep sticker
        # generation available with Pillow's embedded fallback instead of
        # failing the entire quote-sticker command.
        log.warning("Font asset is missing: %s; using Pillow's embedded fallback", path.name)
        return ImageFont.load_default(size=size)
    try:
        # RAQM is optional in Pillow wheels; never request it when the runtime lacks it.
        try:
            raqm_available = bool(features.check_feature("raqm"))
        except (AttributeError, ValueError, OSError):
            raqm_available = False
        if not raqm_available:
            global _RAQM_WARNING_EMITTED
            if not _RAQM_WARNING_EMITTED:
                log.warning(
                    "Pillow RAQM is unavailable; using BASIC layout. "
                    "Complex-script shaping may be limited in this runtime."
                )
                _RAQM_WARNING_EMITTED = True
        layout = ImageFont.Layout.RAQM if raqm_available else ImageFont.Layout.BASIC
        return ImageFont.truetype(str(path), size, layout_engine=layout)
    except (OSError, ValueError) as exc:
        log.warning("Could not load font %s; using Pillow's embedded fallback: %s", path.name, type(exc).__name__)
        return ImageFont.load_default(size=size)


def _is_emoji_cluster(cluster):
    return any(
        ord(ch) >= 0x1F000
        or 0x2600 <= ord(ch) <= 0x27BF
        or ch in ("\ufe0f", "\u200d")
        for ch in cluster
    )


def _clusters(text):
    """Keep emoji modifiers, flags, keycaps, combining marks and ZWJ sequences intact."""
    result = []
    for char in text:
        cp = ord(char)
        is_modifier = 0x1F3FB <= cp <= 0x1F3FF
        is_tag = 0xE0020 <= cp <= 0xE007F
        is_regional = 0x1F1E6 <= cp <= 0x1F1FF
        previous_is_single_regional = bool(
            result and len(result[-1]) == 1
            and 0x1F1E6 <= ord(result[-1][0]) <= 0x1F1FF
        )
        if result and (
            unicodedata.category(char) in {"Mn", "Mc", "Me"}
            or is_modifier
            or is_tag
            or char in ("\ufe0e", "\ufe0f", "\u200c", "\u200d", "\u20e3")
            or result[-1].endswith("\u200d")
            or result[-1].endswith("\u094d")
            or (is_regional and previous_is_single_regional)
        ):
            result[-1] += char
        else:
            result.append(char)
    return result


def _is_arabic_text(value):
    return any(
        0x0600 <= ord(ch) <= 0x06FF
        or 0x0750 <= ord(ch) <= 0x077F
        or 0x08A0 <= ord(ch) <= 0x08FF
        or 0xFB50 <= ord(ch) <= 0xFDFF
        or 0xFE70 <= ord(ch) <= 0xFEFF
        for ch in value
    )


def _shape_arabic_run(value, *, reorder=True):
    """Shape Arabic; bidi reordering is optional for mixed-script labels."""
    if not value or not _is_arabic_text(value):
        return value
    if arabic_reshaper is None:
        return value
    try:
        shaped = arabic_reshaper.reshape(value)
        if not reorder or _bidi_get_display is None:
            return shaped
        return _bidi_get_display(shaped)
    except (ValueError, TypeError):
        log.warning("Arabic shaping failed; retaining original text", exc_info=True)
        return value


def _display_name_uses_ltr(value):
    """Keep mixed-script sender labels LTR when Latin text is the majority."""
    ltr = rtl = 0
    for char in value or "":
        direction = unicodedata.bidirectional(char)
        if direction == "L":
            ltr += 1
        elif direction in {"R", "AL"}:
            rtl += 1
    return ltr >= rtl


def _script_font(cluster, size, cache):
    """Choose a bundled font for the grapheme's base script, not its accents."""
    visible = [
        ch for ch in cluster
        if ch not in ("\u200d", "\ufe0e", "\ufe0f")
        and unicodedata.category(ch) not in {"Mn", "Mc", "Me", "Cf"}
    ]
    bases = visible or [
        ch for ch in cluster
        if ch not in ("\u200d", "\ufe0e", "\ufe0f")
        and unicodedata.category(ch) not in {"Cf"}
    ]
    marks_only = not visible and any(
        unicodedata.category(ch) in {"Mn", "Mc", "Me"} for ch in cluster
    )
    codepoints = [ord(ch) for ch in bases]
    devanagari = any(0x0900 <= cp <= 0x097F or 0xA8E0 <= cp <= 0xA8FF for cp in codepoints)
    meetei = any(0xABC0 <= cp <= 0xABFF for cp in codepoints)
    ethiopic = any(0x1200 <= cp <= 0x139F for cp in codepoints)
    hebrew = any(0x0590 <= cp <= 0x05FF for cp in codepoints)
    ogham = any(0x1680 <= cp <= 0x169F for cp in codepoints)
    mathematical = any(0x1D400 <= cp <= 0x1D7FF or 0x20D0 <= cp <= 0x20FF or 0x2300 <= cp <= 0x23FF for cp in codepoints)
    arabic = _is_arabic_text("".join(bases))
    if meetei:
        candidates = [("meetei", MEETEI_MAYEK_FONT), ("latin", LATIN_FONT)]
    elif mathematical:
        candidates = [("math", MATH_FONT), ("latin", LATIN_FONT)]
    elif ethiopic:
        candidates = [("ethiopic", ETHIOPIC_FONT), ("latin", LATIN_FONT)]
    elif hebrew:
        candidates = [("hebrew", HEBREW_FONT), ("latin", LATIN_FONT)]
    elif ogham:
        candidates = [("ogham", OGHAM_FONT), ("latin", LATIN_FONT)]
    elif arabic:
        candidates = [("arabic", ARABIC_FONT), ("math", MATH_FONT), ("latin", LATIN_FONT)]
    elif devanagari:
        candidates = [("devanagari", DEVANAGARI_FONT), ("latin", LATIN_FONT)]
    else:
        candidates = [("latin", LATIN_FONT), ("math", MATH_FONT),
                      ("meetei", MEETEI_MAYEK_FONT), ("ethiopic", ETHIOPIC_FONT),
                      ("hebrew", HEBREW_FONT), ("ogham", OGHAM_FONT),
                      ("arabic", ARABIC_FONT), ("devanagari", DEVANAGARI_FONT)]
    for family, path in candidates:
        key = (family, size)
        if key not in cache:
            try:
                cache[key] = _load_font(path, size)
            except (OSError, RuntimeError, ValueError):
                cache[key] = None
        font = cache[key]
        # A mark-only grapheme must use a font that actually contains that
        # combining code point. Previously marks_only short-circuited this
        # check and always selected the first (Latin) font, even when the mark
        # existed only in NotoSansMath/Ethiopic/Hebrew. This silently dropped
        # accents and left broken-looking decorative names.
        if font is not None and (
            _font_has_glyph(font, cluster)
            or (not marks_only and bases and _font_has_glyph(font, "".join(bases)))
        ):
            return font
    return cache.get((candidates[0][0], size)) or ImageFont.load_default(size=size)


def _draw_mixed_mark_cluster(draw, xy, cluster, size, fill, cache):
    """Draw the base with its font, then overlay each foreign-script mark on it."""
    x, y = xy
    marks = [ch for ch in cluster if unicodedata.category(ch) in {"Mn", "Mc", "Me"}]
    base = "".join(
        ch for ch in cluster
        if unicodedata.category(ch) not in {"Mn", "Mc", "Me", "Cf"}
        and ch not in ("\ufe0e", "\ufe0f", "\u200d")
    )
    if not base or not marks:
        return None
    base_font = _script_font(base, size, cache)
    if not _font_has_glyph(base_font, base):
        return None
    base_width = float(base_font.getlength(base))
    base_box = base_font.getbbox(base)
    draw.text((x, y), base, font=base_font, fill=fill)
    for index, mark in enumerate(marks):
        mark_font = _script_font(mark, size, cache)
        if not _font_has_glyph(mark_font, mark):
            log.error("Missing combining glyph U+%04X in %s", ord(mark), getattr(mark_font, "path", "<unknown>"))
            continue
        try:
            # A combining mark can be present in cmap while its font has no
            # dotted-circle glyph. Use a real visible anchor from that font so
            # RAQM can apply the mark's GPOS attachment before we isolate it.
            anchor = None
            for candidate in ("◌", "o", "A", "0", "|"):
                if _font_has_glyph(mark_font, candidate):
                    try:
                        if bytes(mark_font.getmask(candidate)):
                            anchor = candidate
                            break
                    except (OSError, ValueError):
                        pass
            if anchor is None:
                path = getattr(mark_font, "path", None)
                if path:
                    key = str(Path(path).resolve())
                    if key not in _FONT_CMAP_CACHE:
                        ttfont = TTFont(key, lazy=True)
                        _FONT_CMAP_CACHE[key] = ttfont.getBestCmap() or {}
                        ttfont.close()
                    for cp in sorted(_FONT_CMAP_CACHE[key]):
                        candidate = chr(cp)
                        if unicodedata.category(candidate)[0] != "L":
                            continue
                        if _font_has_glyph(mark_font, candidate) and bytes(mark_font.getmask(candidate)):
                            anchor = candidate
                            break
            if anchor is None:
                log.error("No visible anchor glyph in font for combining mark U+%04X", ord(mark))
                continue
            combined_box = mark_font.getbbox(anchor + mark)
            width = max(size * 5, combined_box[2] + size * 3, 1)
            height = max(size * 5, combined_box[3] + size * 3, 1)
            origin = (size * 2, size * 2)
            combined = Image.new("L", (width, height), 0)
            anchor_only = Image.new("L", (width, height), 0)
            ImageDraw.Draw(combined).text(origin, anchor + mark, font=mark_font, fill=255)
            ImageDraw.Draw(anchor_only).text(origin, anchor, font=mark_font, fill=255)
            # Subtracting the identical anchor leaves only the attached mark.
            mark_mask = ImageChops.subtract(combined, anchor_only)
            bounds = mark_mask.getbbox()
            if not bounds:
                log.error("Mapped mark U+%04X has no drawable pixels with anchor %r", ord(mark), anchor)
                continue
            mark_mask = mark_mask.crop(bounds)
            mark_x = x + (base_width - mark_mask.width) / 2
            mark_name = unicodedata.name(mark, "")
            if any(token in mark_name for token in ("OVERLAY", "BELOW", "UNDER")):
                mark_y = y + base_box[3] - max(1, mark_mask.height // 2)
            else:
                mark_y = y + base_box[1] - mark_mask.height + size * 0.08
            mark_y -= index * max(1, size // 12)
            draw.bitmap((round(mark_x), round(mark_y)), mark_mask, fill=fill)
            log.debug("Rendered combining mark U+%04X using %s anchor %r at (%d,%d)",
                      ord(mark), Path(getattr(mark_font, "path", "")).name, anchor,
                      round(mark_x), round(mark_y))
        except (OSError, ValueError, TypeError):
            log.exception("Could not render combining mark U+%04X", ord(mark))
    return base_width

def _emoji_png(cluster):
    """Load a pre-bundled 64px Twemoji PNG; never access the network at runtime."""
    key = "-".join(
        f"{ord(ch):x}" for ch in cluster
        if ord(ch) not in (0xFE0E, 0xFE0F)
    )
    if key not in _EMOJI_CACHE:
        path = EMOJI_DIR / f"{key}.png"
        if not path.is_file():
            # Do not draw a generic square/circle in place of an unsupported
            # emoji: it looks like a broken glyph in the finished sticker.
            # Keep layout stable with a transparent advance; known emoji still
            # use the bundled Twemoji PNGs below.
            log.warning("Emoji asset is not bundled: %s; omitting unsupported emoji", key)
            _EMOJI_CACHE[key] = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        else:
            try:
                with Image.open(path) as source:
                    source.load()
                    if source.format != "PNG" or source.size != (64, 64):
                        raise ValueError("Bundled emoji must be a 64x64 PNG")
                    _EMOJI_CACHE[key] = source.convert("RGBA")
            except (OSError, ValueError) as exc:
                log.warning("Emoji asset is invalid: %s; using placeholder", key, exc_info=True)
                # Invalid assets are omitted rather than replaced by a fake
                # square glyph. This avoids introducing a visible box artifact.
                _EMOJI_CACHE[key] = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    return _EMOJI_CACHE[key]


def _font_has_glyph(font, text):
    """Use OpenType cmap coverage; zero-advance combining marks have empty masks."""
    if not text or text.isspace():
        return True
    path = getattr(font, "path", None)
    if path:
        try:
            key = str(Path(path).resolve())
            if key not in _FONT_CMAP_CACHE:
                ttfont = TTFont(key, lazy=True)
                _FONT_CMAP_CACHE[key] = ttfont.getBestCmap() or {}
                ttfont.close()
            cmap = _FONT_CMAP_CACHE[key]
            for char in text:
                if unicodedata.category(char) == "Cf" or char in ("\ufe0e", "\ufe0f"):
                    continue
                glyph_name = cmap.get(ord(char))
                if not glyph_name or glyph_name == ".notdef":
                    return False
            return True
        except (OSError, KeyError, ValueError, TypeError):
            log.exception("OpenType cmap lookup failed for %s", path)
            return False
    # File-less test doubles and Pillow's embedded default font.
    try:
        missing = set()
        for sentinel in ("\U0010FFFF", "\u0378", "\uFFFF"):
            mask = font.getmask(sentinel)
            signature = (getattr(mask, "size", None), bytes(mask))
            if signature[1]:
                missing.add(signature)
        for char in text:
            if unicodedata.category(char) in {"Cf", "Mn", "Me"} or char in ("\ufe0e", "\ufe0f"):
                continue
            actual = font.getmask(char)
            signature = (getattr(actual, "size", None), bytes(actual))
            if not signature[1] or signature in missing:
                return False
        return True
    except (OSError, ValueError, TypeError):
        return False

def _log_cluster_font_diagnostics(value, size, cache):
    """Log each grapheme's code points, selected font and cmap coverage."""
    for cluster in _clusters(value):
        font = _script_font(cluster, size, cache)
        path = getattr(font, "path", None)
        filename = Path(path).name if path else "<embedded>"
        codepoints = " ".join(f"U+{ord(ch):04X}" for ch in cluster)
        log.info("SAM cluster [%s] font=%s _font_has_glyph=%s",
                 codepoints, filename, _font_has_glyph(font, cluster))


def _font_family(cluster):
    codepoints = [ord(ch) for ch in cluster if ch not in ("\u200d", "\ufe0e", "\ufe0f")]
    if any(0x0900 <= cp <= 0x097F or 0xA8E0 <= cp <= 0xA8FF for cp in codepoints):
        return "devanagari"
    return "latin"


def _font_safe_cluster(cluster, font):
    """Keep the original grapheme and its combining marks whenever possible."""
    if _font_has_glyph(font, cluster):
        return cluster

    # Compatibility-normalize only the base spelling; never discard combining
    # marks, variation selectors or joiners from the user's original grapheme.
    output = []
    for char in cluster:
        category = unicodedata.category(char)
        if category in {"Cc", "Cs", "Cf"} or char in ("\ufe0e", "\ufe0f"):
            # Keep format controls in the source name, never paint them as glyphs.
            continue
        if _font_has_glyph(font, char):
            output.append(char)
            continue
        unicode_name = unicodedata.name(char, "")
        match = re.fullmatch(r"LATIN LETTER SMALL CAPITAL ([A-Z])", unicode_name)
        fallback = match.group(1) if match else {"TAI VIET LETTER LOW PO": "P"}.get(unicode_name)
        if fallback and _font_has_glyph(font, fallback):
            output.append(fallback)
        else:
            # Preserve unsupported marks instead of silently deleting them.
            if unicodedata.category(char) in {"Mn", "Mc", "Me"}:
                output.append(char)
            else:
                compatibility = unicodedata.normalize("NFKC", char)
                if compatibility != char and _font_has_glyph(font, compatibility):
                    output.append(compatibility)
                else:
                    output.append(char)
    return "".join(output)

def _measure_cluster(cluster, size, cache):
    if cluster.isspace():
        return size * 0.34
    if _is_emoji_cluster(cluster):
        emoji = _emoji_png(cluster)
        return size * emoji.width / max(1, emoji.height)
    font = _script_font(cluster, size, cache)
    visual = _font_safe_cluster(cluster, font)
    return max(1.0, float(font.getlength(visual)))


def _line_width(clusters, size, cache, *, bidi=True):
    """Measure script runs after applying the same Arabic shaping as drawing."""
    width = 0.0
    run, active_font = [], None

    def flush():
        nonlocal width, run, active_font
        if run:
            value = _shape_arabic_run("".join(run), reorder=bidi)
            width += float(active_font.getlength(value))
        run, active_font = [], None

    for cluster in clusters:
        if _is_emoji_cluster(cluster):
            flush()
            tile = _emoji_png(cluster)
            width += size * tile.width / max(1, tile.height) + 2
            continue
        font = _script_font(cluster, size, cache)
        marks = any(
            unicodedata.category(ch) in {"Mn", "Mc", "Me"} for ch in cluster
        )
        if marks and not _font_has_glyph(font, cluster):
            flush()
            base = "".join(
                ch for ch in cluster
                if unicodedata.category(ch) not in {"Mn", "Mc", "Me", "Cf"}
                and ch not in ("\ufe0e", "\ufe0f", "\u200d")
            )
            if base and _font_has_glyph(font, base):
                width += float(font.getlength(base))
                continue
        if run and font is not active_font:
            flush()
        active_font = font
        run.append(_font_safe_cluster(cluster, font))
    flush()
    return width


def _load_cached_family_font(family, size, cache):
    path = DEVANAGARI_FONT if family == "devanagari" else LATIN_FONT
    key = (family, size)
    if key not in cache:
        cache[key] = _load_font(path, size)
    return cache[key]


def _wrap_rich(text, size, max_width, cache, *, bidi=True):
    """Wrap at word boundaries; split only a word wider than the whole line."""
    lines = []
    # Accept both real line breaks and escaped line-break text pasted by clients.
    text = (text or "").replace("\\n", "\n")

    def append_word_chunks(word, current):
        """Append a single overlong word, splitting only at grapheme boundaries."""
        chunks = []
        chunk = []
        for cluster in _clusters(word):
            candidate = chunk + [cluster]
            if chunk and _line_width(candidate, size, cache, bidi=bidi) > max_width:
                chunks.append("".join(chunk))
                chunk = [cluster]
            else:
                chunk = candidate
        if chunk:
            chunks.append("".join(chunk))
        if current:
            lines.append("".join(current))
        if len(chunks) > 1:
            lines.extend(chunks[:-1])
            return list(_clusters(chunks[-1]))
        return list(_clusters(chunks[0])) if chunks else []

    for paragraph in text.split("\n"):
        current = []
        for word in paragraph.split():
            word_clusters = _clusters(word)
            candidate = current + ([" "] if current else []) + word_clusters
            if current and _line_width(candidate, size, cache, bidi=bidi) > max_width:
                lines.append("".join(current))
                current = []
            if _line_width(word_clusters, size, cache, bidi=bidi) > max_width:
                current = append_word_chunks(word, current)
            else:
                current.extend(([" "] if current else []) + word_clusters)
        lines.append("".join(current))
    return lines or [""]


def _utf16_offset_to_index(text, offset):
    """Translate Telegram UTF-16 code-unit offsets into Python codepoint offsets."""
    units = 0
    for index, char in enumerate(text):
        if units >= offset:
            return index
        units += 2 if ord(char) > 0xFFFF else 1
    return len(text)


def _telegram_entity_ranges(text, entities):
    ranges = []
    for entity in entities or ():
        if not isinstance(entity, dict):
            continue
        try:
            start = _utf16_offset_to_index(text, max(0, int(entity["offset"])))
            end = _utf16_offset_to_index(
                text, max(0, int(entity["offset"]) + int(entity["length"]))
            )
        except (KeyError, TypeError, ValueError):
            continue
        if end > start:
            ranges.append((start, end, str(entity.get("type") or "")))
    return ranges


def _line_source_offsets(source, lines):
    """Map each rendered grapheme to its exact span in the original source."""
    mapped_lines = []
    cursor = 0
    source = source or ""

    def skip_separators():
        nonlocal cursor
        while cursor < len(source):
            if source.startswith("\\n", cursor):
                cursor += 2
            elif source[cursor].isspace():
                cursor += 1
            else:
                break

    for line in lines:
        positions = []
        for cluster in _clusters(line):
            if cluster.isspace():
                start = cursor
                while cursor < len(source) and source[cursor].isspace():
                    cursor += 1
                positions.append((start, cursor if cursor > start else min(len(source), start + 1)))
                continue

            skip_separators()
            if source.startswith(cluster, cursor):
                start = cursor
                cursor += len(cluster)
            else:
                found = source.find(cluster, cursor)
                if found >= 0:
                    start = found
                    cursor = found + len(cluster)
                else:
                    start = cursor
                    cursor = min(len(source), cursor + len(cluster))
            positions.append((start, cursor))
        mapped_lines.append(positions)
    return mapped_lines


def _draw_rich_line(draw, xy, text, size, fill, cache, emoji_layer, *, bidi=True,
                    entities=None, source_offset=0, source_positions=None):
    x, y = xy
    run, active_font, active_styles = [], None, frozenset()
    # Entity offsets are resolved against the original source text by the caller.
    # Here they are supplied as already-normalized codepoint spans.
    ranges = entities or []
    position = source_offset

    def style_at(start, end):
        return frozenset(
            kind for left, right, kind in ranges if left < end and right > start
        )

    def style_fill(styles):
        if "spoiler" in styles:
            return (145, 151, 164, 255)
        if styles.intersection({"text_link", "text_mention", "url", "email", "mention"}):
            return (93, 174, 238, 255)
        return fill

    def flush():
        nonlocal x, run, active_font, active_styles
        if not run:
            return
        value = _shape_arabic_run("".join(run), reorder=bidi)
        value = "".join(
            ch for ch in value
            if unicodedata.category(ch) != "Cf" and ch not in ("\ufe0e", "\ufe0f")
        )
        if not _font_has_glyph(active_font, value):
            log.warning("Font fallback required for quote glyph run: %s",
                        " ".join(f"U+{ord(ch):04X}" for ch in value))
            value = "".join(_font_safe_cluster(cluster, active_font) for cluster in _clusters(value))
        if value:
            width = float(active_font.getlength(value))
            color = style_fill(active_styles)
            if "code" in active_styles or "pre" in active_styles:
                draw.rounded_rectangle(
                    (x - 2, y + 1, x + width + 2, y + size - 1),
                    radius=4, fill=(110, 125, 145, 70),
                )
            stroke = 1 if "bold" in active_styles else 0
            if "italic" in active_styles:
                shear = max(2, round(size * 0.22))
                layer = Image.new("RGBA", (max(1, round(width + shear + 4)), max(size * 2, 32)), (0, 0, 0, 0))
                layer_draw = ImageDraw.Draw(layer)
                layer_draw.text(
                    (0, 0), value, font=active_font, fill=color,
                    stroke_width=stroke, stroke_fill=color,
                )
                slanted = layer.transform(
                    layer.size, Image.Transform.AFFINE,
                    (1, -0.22, shear, 0, 1, 0),
                    resample=Image.Resampling.BICUBIC,
                )
                emoji_layer.alpha_composite(slanted, (int(x), int(y)))
                width += shear
            else:
                draw.text(
                    (x, y), value, font=active_font, fill=color,
                    stroke_width=stroke, stroke_fill=color,
                )
            if "underline" in active_styles or "text_link" in active_styles or "url" in active_styles:
                draw.line((x, y + size + 1, x + width, y + size + 1), fill=color, width=1)
            if "strikethrough" in active_styles:
                draw.line((x, y + size * 0.52, x + width, y + size * 0.52), fill=color, width=1)
            x += width
        run, active_font, active_styles = [], None, frozenset()

    for cluster_index, cluster in enumerate(_clusters(text)):
        if source_positions is not None and cluster_index < len(source_positions):
            cluster_start, cluster_end = source_positions[cluster_index]
        else:
            cluster_start, cluster_end = position, position + len(cluster)
        styles = style_at(cluster_start, cluster_end)
        if _is_emoji_cluster(cluster):
            flush()
            tile = _emoji_png(cluster)
            target_h = max(1, size)
            target_w = max(1, round(tile.width * target_h / tile.height))
            tile = tile.resize((target_w, target_h), Image.Resampling.LANCZOS)
            emoji_layer.alpha_composite(tile, (int(x), int(y + 2)))
            x += target_w + 2
        else:
            candidate_font = _script_font(cluster, size, cache)
            has_marks = any(
                unicodedata.category(ch) in {"Mn", "Mc", "Me"} for ch in cluster
            )
            if has_marks and not _font_has_glyph(candidate_font, cluster):
                flush()
                mixed_width = _draw_mixed_mark_cluster(
                    draw, (x, y), cluster, size, style_fill(styles), cache,
                )
                if mixed_width is not None:
                    x += mixed_width
                    position = cluster_end
                    continue
            if run and (candidate_font is not active_font or styles != active_styles):
                flush()
            active_font = candidate_font
            active_styles = styles
            run.append(_font_safe_cluster(cluster, candidate_font))
        position = cluster_end
    flush()
    return x

def normalize_and_shape_text(value):
    """Preserve the user's exact Unicode spelling; sanitize controls only."""
    value = (value or "").replace("\r", "").replace("\x00", "")
    value = "".join(
        char for char in value
        if char in "\n\t" or unicodedata.category(char) not in {"Cc", "Cs"}
    )
    # Only collapse actual spaces/tabs; a literal 't' is ordinary name text.
    value = re.sub(r"[ \t]+", " ", value)
    value = re.sub(r"\n[ \t]*\n(?:[ \t]*\n)+", "\n\n", value)
    return value.strip(" \n\t")

def normalize_body_text(value):
    """Preserve exact user-supplied Unicode typography while removing unsafe controls."""
    value = (value or "").replace("\r\n", "\n").replace("\r", "\n")
    value = "".join(
        char for char in value
        if char in "\n\t" or unicodedata.category(char) not in {"Cc", "Cs"}
    )
    return value
def _normalize_preview_text(value):
    """Normalize sender-like preview labels without altering the quote body."""
    return normalize_and_shape_text(value)


_clean_quote_text = normalize_and_shape_text


def _preview_dimensions(lines, size, cache):
    """Return metric-based line height and padded preview height."""
    if not lines:
        return 0, 0
    font = _script_font("Ag", size, cache)
    try:
        box = font.getbbox("Ag")
        glyph_height = max(1, box[3] - box[1])
    except (AttributeError, OSError, ValueError):
        glyph_height = size
    line_height = max(size + 3, glyph_height + 5)
    return line_height, 12 + len(lines) * line_height


def _ellipsize_rich(text, size, max_width, cache):
    clusters = _clusters(text)
    while clusters and _line_width(clusters + ["…"], size, cache) > max_width:
        clusters.pop()
    return "".join(clusters).rstrip() + "…"


def _color_luminance(color):
    """Calculate perceived luminance from RGB or RGBA input."""
    red, green, blue = tuple(color[:3])
    return 0.299 * red + 0.587 * green + 0.114 * blue


def _quote_preview_palette(bubble_color=None, gradient_colors=None, text_color=None):
    """Return adaptive reply-pill fill and the quote bubble's readable text fill."""
    if gradient_colors:
        stops = [tuple(color[:3]) for color in gradient_colors] or [DARK_BUBBLE[:3]]
        base = tuple(round(sum(stop[channel] for stop in stops) / len(stops))
                     for channel in range(3))
    else:
        source = bubble_color or DARK_BUBBLE
        base = tuple(source[:3])
    is_light = _color_luminance(base) > 160
    overlay = (0, 0, 0) if is_light else (255, 255, 255)
    alpha = 40
    pill_fill = tuple(
        round((base[channel] * (255 - alpha) + overlay[channel] * alpha) / 255)
        for channel in range(3)
    ) + (255,)
    bubble_text_fill = text_color or (
        (24, 27, 35, 255) if is_light else (246, 247, 250, 255)
    )
    return pill_fill, bubble_text_fill


def _quote_sender_text_color(bubble_color=None, gradient_colors=None):
    """Give the sender a subtle accent while preserving contrast on every bubble."""
    if gradient_colors:
        stops = [tuple(color[:3]) for color in gradient_colors] or [DARK_BUBBLE[:3]]
        base = tuple(round(sum(stop[channel] for stop in stops) / len(stops))
                     for channel in range(3))
    else:
        base = tuple((bubble_color or DARK_BUBBLE)[:3])
    return (24, 27, 35, 255) if _color_luminance(base) > 160 else (112, 207, 190, 255)


def _quote_card_geometry(card_width, card_height, canvas_size=512,
                         avatar_size=54, avatar_gap=8, min_margin=16):
    """Center the bubble+avatar as one unit and keep the avatar fully outside."""
    max_bubble_width = canvas_size - (2 * min_margin) - avatar_size - avatar_gap
    if card_width > max_bubble_width:
        raise ValueError("quote bubble is too wide to preserve the avatar margin")
    group_width = avatar_size + avatar_gap + card_width
    group_left = (canvas_size - group_width) // 2
    bubble_left = group_left + avatar_size + avatar_gap
    top = (canvas_size - card_height) // 2
    bubble_box = (bubble_left, top, bubble_left + card_width, top + card_height)
    avatar_box = (
        group_left, top + card_height - avatar_size,
        group_left + avatar_size, top + card_height,
    )
    return bubble_box, avatar_box


def render_quote_sticker(text, sender_name="Telegram User", avatar_bytes=None,
                         photo_bytes=None, reply_preview=None, bubble_color=None,
                         gradient_colors=None, text_color=None, sender_color=None, entities=None,
                         reply_entities=None, sender_subtitle=None, image_only=False, crop_media=False,
                         bubble_radius=32):
    """Render a compact, content-sized quote card or an image-only sticker."""
    if image_only:
        if not photo_bytes:
            raise ValueError("image_decode: no image bytes supplied")
        try:
            with Image.open(io.BytesIO(photo_bytes)) as source:
                if getattr(source, "is_animated", False):
                    source.seek(0)
                source.load()
                photo_source = source.convert("RGBA")
                photo = (
                    ImageOps.fit(photo_source, (480, 480), method=Image.Resampling.LANCZOS)
                    if crop_media else
                    ImageOps.contain(photo_source, (480, 480), method=Image.Resampling.LANCZOS)
                )
        except (OSError, ValueError) as exc:
            raise ValueError("image_decode: replied media is not a readable image/frame") from exc
        image_canvas = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
        image_canvas.alpha_composite(photo, ((512-photo.width)//2, (512-photo.height)//2))
        output = io.BytesIO()
        try:
            image_canvas.save(output, "WEBP", quality=88, method=6)
            data = output.getvalue()
            if len(data) > MAX_STICKER_BYTES:
                output = io.BytesIO()
                image_canvas.save(output, "WEBP", quality=72, method=6)
                data = output.getvalue()
        except (OSError, ValueError) as exc:
            raise ValueError("webp_encode: image sticker encoding failed") from exc
        if len(data) > MAX_STICKER_BYTES:
            raise ValueError("size_limit: image sticker exceeds Telegram's 512 KB limit")
        return data

    cache = {}
    body = normalize_body_text(text)[:MAX_QUOTE_CHARS] or " "
    sender_name = normalize_and_shape_text(sender_name or "Telegram User") or "Telegram User"
    _log_cluster_font_diagnostics(sender_name, 25, cache)
    preview = _normalize_preview_text(reply_preview or "")[:180]
    body_entity_ranges = _telegram_entity_ranges(body, entities)
    reply_entity_ranges = _telegram_entity_ranges(preview, reply_entities)
    subtitle_text = normalize_and_shape_text(sender_subtitle or "")[:40]

    # Pick the bubble width from measured content, not a fixed minimum card.
    # Telegram still receives a 512x512 sticker canvas, but the visible card
    # grows/shrinks around its text while preserving room for the avatar.
    max_inner_width = 348
    # Show the actual Telegram sender name; never inject a fixed bot/brand label.
    name_size = 27
    sender_display = sender_name
    sender_width = _line_width(_clusters(sender_name), name_size, cache)
    if sender_width > max_inner_width:
        sender_display = _ellipsize_rich(
            sender_name, name_size, max_inner_width, cache,
        )
        sender_width = _line_width(_clusters(sender_display), name_size, cache)

    preview_size = 16
    preview_lines = _wrap_rich(preview, preview_size, max_inner_width, cache)[:2] if preview else []
    body_size = MAX_QUOTE_FONT_SIZE
    body_lines = _wrap_rich(body, body_size, max_inner_width, cache)
    while body_size > MIN_QUOTE_FONT_SIZE and len(body_lines) > MAX_QUOTE_LINES:
        body_size -= 1
        body_lines = _wrap_rich(body, body_size, max_inner_width, cache)
    body_width = max((
        _line_width(_clusters(line), body_size, cache) for line in body_lines
    ), default=0)

    # The main quote determines the card width. Reply context is inset into
    # that same card and wraps inside it without changing selected-message typography.
    card_width = int(max(190, min(396, max(
        sender_width + 94, body_width + 48,
    ))))
    body_inner_width = card_width - 48
    preview_inner_width = card_width - 52

    # Reflow at the final measured width and reduce type size only when needed.
    body_lines = _wrap_rich(body, body_size, body_inner_width, cache)
    while body_size > MIN_QUOTE_FONT_SIZE and len(body_lines) > MAX_QUOTE_LINES:
        body_size -= 1
        body_lines = _wrap_rich(body, body_size, body_inner_width, cache)
    preview_lines = _wrap_rich(preview, preview_size, preview_inner_width, cache) if preview else []
    if len(preview_lines) > 2:
        preview_lines = preview_lines[:2]
        preview_lines[-1] = _ellipsize_rich(
            preview_lines[-1], preview_size, preview_inner_width, cache,
        )
    preview_line_height, preview_height = _preview_dimensions(preview_lines, preview_size, cache)
    body_line_height = body_size + 4
    header_height = max(58, 22 + name_size + 3 + (14 if subtitle_text else 0))
    gap = 12 if preview_lines else 0
    body_top_padding = 14
    bottom_padding = 18
    max_card_height = 448
    available_body_height = max_card_height - header_height - gap - preview_height - body_top_padding - bottom_padding
    max_body_lines = max(1, available_body_height // body_line_height)
    if len(body_lines) > max_body_lines:
        body_lines = body_lines[:max_body_lines]
        body_lines[-1] = _ellipsize_rich(
            body_lines[-1], body_size, body_inner_width, cache,
        )
    body_height = len(body_lines) * body_line_height
    content_height = header_height + gap + preview_height + body_top_padding + body_height + bottom_padding
    card_height = max(112, min(max_card_height, content_height))
    avatar_size = 76
    box, avatar_box = _quote_card_geometry(card_width, card_height, avatar_size=avatar_size)
    left, top = box[:2]

    pill_fill, bubble_text_fill = _quote_preview_palette(
        bubble_color=bubble_color, gradient_colors=gradient_colors,
        text_color=text_color,
    )
    if gradient_colors:
        preview_base = tuple(
            round(sum(tuple(color[:3])[channel] for color in gradient_colors) / len(gradient_colors))
            for channel in range(3)
        )
    else:
        preview_base = bubble_color or DARK_BUBBLE
    preview_text_fill = (
        bubble_text_fill if _color_luminance(preview_base) > 160
        else (190, 198, 211, 255)
    )
    canvas = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    if gradient_colors:
        stops = [tuple(color[:3]) for color in gradient_colors] or [DARK_BUBBLE[:3]]
        if len(stops) == 1:
            stops *= 2
        # Interpolate one horizontal scanline, then expand it in native Pillow
        # code instead of assigning 262k pixels in nested Python loops.
        strip = Image.new("RGBA", (512, 1), (0, 0, 0, 0))
        strip_pixels = []
        for x in range(512):
            p = x / 511 * (len(stops) - 1)
            idx = min(int(p), len(stops) - 2)
            t = p - idx
            rgb = tuple(
                round(stops[idx][channel] * (1 - t) + stops[idx + 1][channel] * t)
                for channel in range(3)
            )
            strip_pixels.append(rgb + (255,))
        strip.putdata(strip_pixels)
        base = strip.resize((512, 512), Image.Resampling.NEAREST)
        mask = Image.new("L", (512,512), 0)
        ImageDraw.Draw(mask).rounded_rectangle(box, radius=max(0, int(bubble_radius)), fill=255)
        base.putalpha(mask)
        canvas.alpha_composite(base)
    else:
        draw.rounded_rectangle(box, radius=max(0, int(bubble_radius)), fill=bubble_color or DARK_BUBBLE)

    # Small lower-left speech tail, matching the quote bubble.
    if not gradient_colors and bubble_radius > 0:
        draw.polygon(
            [(left+18, top+card_height-28),
             (left+42, top+card_height-28),
             (left+12, top+card_height-4)],
            fill=bubble_color or DARK_BUBBLE,
        )

    avatar = None
    if avatar_bytes:
        try:
            avatar = Image.open(io.BytesIO(avatar_bytes)).convert("RGBA")
            avatar = ImageOps.fit(avatar, (avatar_size, avatar_size),
                                  method=Image.Resampling.LANCZOS)
        except (OSError, ValueError):
            log.warning("Quote avatar decode failed; using initials", exc_info=True)
    if avatar is None:
        avatar = Image.new("RGBA", (avatar_size, avatar_size), AVATAR_FALLBACK)
        _first = next((c for c in sender_name if c.isalnum()), "?")
        initial = normalize_and_shape_text(_first.upper()) or "?"
        initial_font = _script_font(initial, 28, cache)
        ad = ImageDraw.Draw(avatar)
        bb = ad.textbbox((0,0), initial, font=initial_font)
        ad.text(((avatar_size-(bb[2]-bb[0]))/2-bb[0],
                 (avatar_size-(bb[3]-bb[1]))/2-bb[1]),
                initial, font=initial_font, fill=(255,255,255,255))
    mask = Image.new("L", (avatar_size,avatar_size), 0)
    ImageDraw.Draw(mask).ellipse((0,0,avatar_size-1,avatar_size-1), fill=255)
    avatar.putalpha(mask)
    canvas.alpha_composite(avatar, avatar_box[:2])

    draw = ImageDraw.Draw(canvas)
    name_y = top + 18
    # Sender identity comes from the quoted Telegram message, not a fixed label.
    sender_text_fill = sender_color or bubble_text_fill
    _draw_rich_line(
        draw, (left + 24, name_y), sender_display, name_size,
        sender_text_fill, cache, canvas,
    )
    if subtitle_text:
        subtitle_y = top + header_height - 19
        draw.text((left+25, subtitle_y), subtitle_text, fill=TEXT_MUTED,
                  font=_script_font("A", 14, cache))
    y = top + header_height
    if preview_lines:
        pill_top = y
        pill_bottom = y + preview_height
        draw.rounded_rectangle((left+18, pill_top, left+card_width-18, pill_bottom),
                               radius=13, fill=pill_fill)
        draw.rounded_rectangle((left+18, pill_top, left+22, pill_bottom),
                               radius=2, fill=(73, 211, 185, 255))
        preview_positions = _line_source_offsets(preview, preview_lines)
        for idx,line in enumerate(preview_lines):
            _draw_rich_line(
                draw, (left+34,y+6+idx*preview_line_height), line, 16,
                preview_text_fill, cache, canvas,
                entities=reply_entity_ranges, source_positions=preview_positions[idx],
            )
        y += preview_height + 12
    y += body_top_padding
    body_positions = _line_source_offsets(body, body_lines)
    for index, line in enumerate(body_lines):
        x = left + 24
        _draw_rich_line(
            draw, (x,y), line, body_size, bubble_text_fill, cache, canvas,
            entities=body_entity_ranges, source_positions=body_positions[index],
        )
        y += body_line_height

    output = io.BytesIO()
    try:
        canvas.save(output, "WEBP", quality=90, method=6)
        data = output.getvalue()
        if len(data) > MAX_STICKER_BYTES:
            output = io.BytesIO()
            canvas.save(output, "WEBP", quality=75, method=6)
            data = output.getvalue()
    except (OSError, ValueError) as exc:
        raise ValueError("webp_encode: quote card encoding failed") from exc
    if len(data) > MAX_STICKER_BYTES:
        raise ValueError("size_limit: quote sticker exceeds Telegram's 512 KB limit")
    return data


def render_text_sticker(text, colors=None, rounded=False, sender_name="Telegram User",
                        avatar_bytes=None, gradient=False):
    bubble_color = None
    gradient_colors = None
    if gradient:
        gradient_colors = colors or DEFAULT_GRADIENT
    elif colors:
        bubble_color = tuple(colors[0]) + ((255,) if len(colors[0]) == 3 else ())
    return render_quote_sticker(text, sender_name, avatar_bytes,
                                bubble_color=bubble_color,
                                gradient_colors=gradient_colors,
                                bubble_radius=32 if rounded else 0)


def render_meme_image(photo_bytes, upper_text="", lower_text=""):
    """Render an image with adaptive, outlined top/bottom meme captions."""
    if not photo_bytes:
        raise ValueError("No image data was supplied.")
    upper_text = normalize_body_text(upper_text or "").strip()[:180]
    lower_text = normalize_body_text(lower_text or "").strip()[:180]
    if not upper_text and not lower_text:
        raise ValueError("At least one meme caption is required.")

    try:
        with Image.open(io.BytesIO(photo_bytes)) as source:
            if getattr(source, "is_animated", False):
                source.seek(0)
            if source.width * source.height > 25_000_000:
                raise ValueError("Image dimensions exceed the 25 megapixel processing limit.")
            source.load()
            base = source.convert("RGBA")
    except ValueError:
        raise
    except OSError as exc:
        raise ValueError("The replied media is not a supported image.") from exc

    # Keep the original image visible inside the Telegram sticker canvas.
    fitted = ImageOps.contain(base, (512, 512), method=Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
    canvas.alpha_composite(fitted, ((512 - fitted.width) // 2, (512 - fitted.height) // 2))
    draw = ImageDraw.Draw(canvas)
    cache = {}

    def prepare_lines(value, max_height):
        if not value:
            return [], 0, 0
        size = 46
        while size >= 18:
            lines = _wrap_rich(value, size, 468, cache)
            line_height = max(size + 7, 24)
            if len(lines) * line_height <= max_height:
                return lines, size, line_height
            size -= 2
        lines = _wrap_rich(value, 18, 468, cache)
        line_height = 25
        max_lines = max(1, max_height // line_height)
        if len(lines) > max_lines:
            lines = lines[:max_lines]
            lines[-1] = _ellipsize_rich(lines[-1], 18, 468, cache)
        return lines, 18, line_height

    # Reserve separate top and bottom bands so long captions cannot collide.
    upper_lines, upper_size, upper_line_height = prepare_lines(upper_text, 142)
    lower_lines, lower_size, lower_line_height = prepare_lines(lower_text, 142)

    def draw_caption(lines, size, line_height, y):
        for line in lines:
            width = _line_width(_clusters(line), size, cache)
            x = max(12, (512 - width) // 2)
            # Outline pass uses the same script-aware and emoji-aware renderer
            # as quote cards, so mixed Unicode names and emoji remain intact.
            outline = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
            outline_draw = ImageDraw.Draw(outline)
            for dx, dy in ((-2, 0), (2, 0), (0, -2), (0, 2)):
                _draw_rich_line(
                    outline_draw, (x + dx, y + dy), line, size,
                    (0, 0, 0, 255), cache, outline,
                )
            canvas.alpha_composite(outline)
            _draw_rich_line(
                draw, (x, y), line, size, (255, 255, 255, 255), cache, canvas,
            )
            y += line_height
        return y

    if upper_lines:
        draw_caption(upper_lines, upper_size, upper_line_height, 14)
    if lower_lines:
        total = len(lower_lines) * lower_line_height
        draw_caption(lower_lines, lower_size, lower_line_height, 498 - total)

    output = io.BytesIO()
    try:
        canvas.save(output, "WEBP", quality=88, method=6)
        data = output.getvalue()
        if len(data) > MAX_STICKER_BYTES:
            output = io.BytesIO()
            canvas.save(output, "WEBP", quality=72, method=6)
            data = output.getvalue()
    except (OSError, ValueError) as exc:
        raise ValueError("Meme sticker encoding failed.") from exc
    if len(data) > MAX_STICKER_BYTES:
        raise ValueError("Meme sticker exceeds Telegram's 512 KB limit.")
    return data
