"""Bundled-font Pillow renderer for Disha quote stickers.

Font files are expected in assets/fonts; rendering never searches host system fonts.
"""
import io
import logging
import re
import unicodedata
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from ui.theme import (
    AVATAR_FALLBACK, CARD_BOX, CARD_RADIUS, DARK_BUBBLE, DEFAULT_GRADIENT,
    MAX_QUOTE_CHARS, MAX_QUOTE_LINES, MAX_STICKER_BYTES, MIN_QUOTE_FONT_SIZE,
    MAX_QUOTE_FONT_SIZE, REPLY_BUBBLE, TEXT_MUTED, TEXT_PRIMARY, SOLID_COLORS,
)

log = logging.getLogger("disha.stickers.renderer")
FONT_DIR = Path(__file__).resolve().parents[1] / "assets" / "fonts"
LATIN_FONT = FONT_DIR / "NotoSans-Regular.ttf"
DEVANAGARI_FONT = FONT_DIR / "NotoSansDevanagari-Regular.ttf"
EMOJI_DIR = Path(__file__).resolve().parents[1] / "assets" / "emoji"
_EMOJI_CACHE = {}


class MissingGlyphError(ValueError):
    """Raised when a bundled font cannot represent a requested glyph."""


def _load_font(path, size, *, embedded_color=False):
    """Load a bundled font, with Pillow's embedded Latin font as a safe fallback.

    A missing Latin font must not disable quote stickers; emoji are rendered
    from their own bundled PNG assets. Unsupported scripts use glyph fallback.
    """
    if not path.is_file():
        if path == LATIN_FONT:
            log.warning("Bundled Latin font is missing; using Pillow's embedded fallback")
            return ImageFont.load_default(size=size)
        raise RuntimeError(f"Bundled font asset is missing: {path.name}")
    try:
        return ImageFont.truetype(str(path), size,
                                  layout_engine=ImageFont.Layout.RAQM)
    except (OSError, ValueError) as exc:
        if path == LATIN_FONT:
            log.warning("Could not load bundled Latin font; using Pillow's embedded fallback")
            return ImageFont.load_default(size=size)
        raise RuntimeError(f"Could not load bundled font: {path.name}") from exc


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
            unicodedata.combining(char)
            or is_modifier
            or is_tag
            or char in ("\ufe0e", "\ufe0f", "\u200d", "\u20e3")
            or result[-1].endswith("\u200d")
            or result[-1].endswith("\u094d")
            or (is_regional and previous_is_single_regional)
        ):
            result[-1] += char
        else:
            result.append(char)
    return result


def _script_font(cluster, size, cache):
    """Choose a bundled font by Unicode script; never assume Latin covers all text."""
    codepoints = [ord(ch) for ch in cluster if ch not in ("\u200d", "\ufe0e", "\ufe0f")]
    if any(0x0900 <= cp <= 0x097F or 0xA8E0 <= cp <= 0xA8FF for cp in codepoints):
        path, family = DEVANAGARI_FONT, "devanagari"
    else:
        path, family = LATIN_FONT, "latin"
    key = (family, size)
    if key not in cache:
        cache[key] = _load_font(path, size)
    return cache[key]


def _emoji_png(cluster):
    """Load a pre-bundled 64px Twemoji PNG; never access the network at runtime."""
    key = "-".join(
        f"{ord(ch):x}" for ch in cluster
        if ord(ch) not in (0xFE0E, 0xFE0F)
    )
    if key not in _EMOJI_CACHE:
        path = EMOJI_DIR / f"{key}.png"
        if not path.is_file():
            # A new Unicode emoji may not be in the curated offline Twemoji set.
            # Keep the quote usable instead of failing the whole sticker.
            log.warning("Emoji asset is not bundled: %s; using placeholder", key)
            tile = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
            placeholder = Image.new("RGBA", (56, 56), (92, 101, 116, 255))
            ImageDraw.Draw(placeholder).rounded_rectangle((0, 0, 55, 55), radius=14, fill=(92, 101, 116, 255))
            label_font = ImageFont.load_default(size=34)
            label = "?"
            box = ImageDraw.Draw(placeholder).textbbox((0, 0), label, font=label_font)
            ImageDraw.Draw(placeholder).text(
                ((56 - (box[2] - box[0])) / 2 - box[0],
                 (56 - (box[3] - box[1])) / 2 - box[1]),
                label, font=label_font, fill=(255, 255, 255, 255),
            )
            tile.alpha_composite(placeholder, (4, 4))
            _EMOJI_CACHE[key] = tile
        else:
            try:
                with Image.open(path) as source:
                    source.load()
                    if source.format != "PNG" or source.size != (64, 64):
                        raise ValueError("Bundled emoji must be a 64x64 PNG")
                    _EMOJI_CACHE[key] = source.convert("RGBA")
            except (OSError, ValueError) as exc:
                log.warning("Emoji asset is invalid: %s; using placeholder", key, exc_info=True)
                tile = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
                placeholder = Image.new("RGBA", (56, 56), (92, 101, 116, 255))
                ImageDraw.Draw(placeholder).rounded_rectangle((0, 0, 55, 55), radius=14, fill=(92, 101, 116, 255))
                ImageDraw.Draw(placeholder).text((20, 13), "?", font=ImageFont.load_default(size=34),
                                                 fill=(255, 255, 255, 255))
                tile.alpha_composite(placeholder, (4, 4))
                _EMOJI_CACHE[key] = tile
    return _EMOJI_CACHE[key]


def _font_has_glyph(font, text):
    """Compare a glyph mask against the font's .notdef mask."""
    if text.isspace():
        return True
    try:
        missing = bytes(font.getmask("\U0010FFFF"))
        actual = bytes(font.getmask(text))
        return bool(actual) and actual != missing
    except (OSError, ValueError):
        return False


def _font_family(cluster):
    codepoints = [ord(ch) for ch in cluster if ch not in ("\\u200d", "\\ufe0e", "\\ufe0f")]
    if any(0x0900 <= cp <= 0x097F or 0xA8E0 <= cp <= 0xA8FF for cp in codepoints):
        return "devanagari"
    return "latin"


def _measure_cluster(cluster, size, cache):
    if cluster.isspace():
        return size * 0.34
    if _is_emoji_cluster(cluster):
        emoji = _emoji_png(cluster)
        return size * emoji.width / max(1, emoji.height)
    font = _script_font(cluster, size, cache)
    if not _font_has_glyph(font, cluster):
        log.warning("Using fallback width for unsupported text glyph cluster: %s",
                    " ".join(f"U+{ord(ch):04X}" for ch in cluster))
        return max(1.0, size * 0.62)
    return max(1.0, float(font.getlength(cluster)))


def _line_width(clusters, size, cache):
    """Measure shaped text runs together so Indic ligatures are not measured as isolated glyphs."""
    width = 0.0
    run, family = [], None
    for cluster in clusters:
        if _is_emoji_cluster(cluster):
            if run:
                font = _load_cached_family_font(family, size, cache)
                width += float(font.getlength("".join(run)))
                run, family = [], None
            tile = _emoji_png(cluster)
            width += size * tile.width / max(1, tile.height) + 2
            continue
        next_family = _font_family(cluster)
        if run and next_family != family:
            font = _load_cached_family_font(family, size, cache)
            width += float(font.getlength("".join(run)))
            run = []
        family = next_family
        run.append(cluster)
    if run:
        font = _load_cached_family_font(family, size, cache)
        width += float(font.getlength("".join(run)))
    return width


def _load_cached_family_font(family, size, cache):
    path = DEVANAGARI_FONT if family == "devanagari" else LATIN_FONT
    key = (family, size)
    if key not in cache:
        cache[key] = _load_font(path, size)
    return cache[key]


def _wrap_rich(text, size, max_width, cache):
    lines = []
    for paragraph in (text or "").splitlines() or [""]:
        current = []
        for cluster in _clusters(paragraph):
            candidate = current + [cluster]
            if current and _line_width(candidate, size, cache) > max_width:
                lines.append("".join(current))
                current = [cluster]
            else:
                current = candidate
        lines.append("".join(current))
    return lines or [""]


def _draw_rich_line(draw, xy, text, size, fill, cache, emoji_layer):
    x, y = xy
    run, family = [], None

    def flush():
        nonlocal x, run, family
        if not run:
            return
        font = _load_cached_family_font(family, size, cache)
        value = "".join(run)
        if not _font_has_glyph(font, value):
            # A missing glyph must never abort the entire quote. Preserve supported
            # shaped runs and replace only unsupported grapheme clusters with a box.
            safe_clusters = []
            for cluster in _clusters(value):
                if _font_has_glyph(font, cluster):
                    safe_clusters.append(cluster)
                else:
                    log.warning("Replacing unsupported quote glyph cluster: %s",
                                " ".join(f"U+{ord(ch):04X}" for ch in cluster))
                    safe_clusters.append("□")
            value = "".join(safe_clusters)
        # Pillow's RAQM layout engine shapes the entire script run (e.g. Hindi matras/ligatures).
        draw.text((x, y), value, font=font, fill=fill)
        x += float(font.getlength(value))
        run, family = [], None

    for cluster in _clusters(text):
        if _is_emoji_cluster(cluster):
            flush()
            tile = _emoji_png(cluster)
            target_h = max(1, size)
            target_w = max(1, round(tile.width * target_h / tile.height))
            tile = tile.resize((target_w, target_h), Image.Resampling.LANCZOS)
            emoji_layer.alpha_composite(tile, (int(x), int(y + 2)))
            x += target_w + 2
        else:
            next_family = _font_family(cluster)
            if run and next_family != family:
                flush()
            family = next_family
            run.append(cluster)
    flush()
    return x


def _clean_quote_text(value):
    # Mathematical alphanumeric styles normalize to ordinary Latin; Telegram
    # display names often mix bold Unicode with small-cap modifier letters.
    value = unicodedata.normalize("NFKC", (value or "").replace("\r", "").replace("\x00", ""))
    normalized = []
    for char in value:
        char_name = unicodedata.name(char, "")
        if "LATIN LETTER SMALL CAPITAL " in char_name:
            letter = char_name.rsplit(" ", 1)[-1]
            if len(letter) == 1 and letter.isalpha():
                char = letter.lower()
        normalized.append(char)
    value = "".join(normalized)
    value = re.sub(r"(?<!\w)#[\w\u00c0-\u024f]+", "", value)
    value = re.sub(r"(?m)^\s*[.。·…]{1,}\s*$", "", value)
    value = re.sub(r"[ \t]+", " ", value)
    value = re.sub(r"\n[ \t]*\n(?:[ \t]*\n)+", "\n\n", value)
    return value.strip(" \n\t")


def render_quote_sticker(text, sender_name="Telegram User", avatar_bytes=None,
                         photo_bytes=None, reply_preview=None, bubble_color=None,
                         gradient_colors=None, text_color=None,
                         sender_subtitle="Telegram message", image_only=False):
    if image_only and photo_bytes:
        try:
            with Image.open(io.BytesIO(photo_bytes)) as source:
                if getattr(source, "is_animated", False):
                    source.seek(0)
                source.load()
                photo = ImageOps.contain(source.convert("RGBA"), (512, 512),
                                         method=Image.Resampling.LANCZOS)
            image_canvas = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
            image_canvas.alpha_composite(photo, ((512-photo.width)//2, (512-photo.height)//2))
            output = io.BytesIO()
            image_canvas.save(output, "WEBP", quality=88, method=6)
            data = output.getvalue()
            if len(data) > MAX_STICKER_BYTES:
                output = io.BytesIO()
                image_canvas.save(output, "WEBP", quality=72, method=6)
                data = output.getvalue()
            if len(data) > MAX_STICKER_BYTES:
                raise ValueError("Rendered image sticker exceeds Telegram's 512 KB limit")
            return data
        except (OSError, ValueError) as exc:
            raise ValueError("Replied media could not be decoded as an image/frame") from exc

    """Render a 512px quote bubble; gradient is only used when explicitly requested."""
    canvas = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
    mask = Image.new("L", (512, 512), 0)
    ImageDraw.Draw(mask).rounded_rectangle(CARD_BOX, radius=CARD_RADIUS, fill=255)

    if gradient_colors:
        stops = [tuple(color[:3]) for color in gradient_colors]
        if len(stops) < 2:
            stops = [tuple(stops[0]), tuple(stops[0])]
        base = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
        px = base.load()
        for x in range(512):
            p = x / 511 * (len(stops) - 1)
            idx = min(int(p), len(stops) - 2)
            t = p - idx
            a, b = stops[idx], stops[idx + 1]
            color = tuple(round(a[k] * (1 - t) + b[k] * t) for k in range(3)) + (255,)
            for y in range(512):
                px[x, y] = color
        base.putalpha(mask)
        canvas.alpha_composite(base)
    else:
        fill = bubble_color or DARK_BUBBLE
        ImageDraw.Draw(canvas).rounded_rectangle(CARD_BOX, radius=CARD_RADIUS, fill=fill)

    draw = ImageDraw.Draw(canvas)
    cache = {}
    sender_name = _clean_quote_text(sender_name or "Telegram User")[:48] or "Telegram User"
    body = _clean_quote_text(text)[:MAX_QUOTE_CHARS]
    preview = _clean_quote_text(reply_preview or "")[:240]

    avatar_size = 70
    avatar = None
    if avatar_bytes:
        try:
            avatar = Image.open(io.BytesIO(avatar_bytes)).convert("RGBA")
            avatar = ImageOps.fit(avatar, (avatar_size, avatar_size),
                                  method=Image.Resampling.LANCZOS)
        except (OSError, ValueError):
            log.info("Quote avatar could not be decoded; using initials", exc_info=True)
    if avatar is None:
        avatar = Image.new("RGBA", (avatar_size, avatar_size), AVATAR_FALLBACK)
        ad = ImageDraw.Draw(avatar)
        initial = sender_name[:1].upper()
        font = _script_font(initial, 36, cache)
        bb = ad.textbbox((0, 0), initial, font=font)
        ad.text(((avatar_size - (bb[2] - bb[0])) / 2 - bb[0],
                 (avatar_size - (bb[3] - bb[1])) / 2 - bb[1]),
                initial, font=font, fill=(255, 255, 255, 255))
    avatar_mask = Image.new("L", (avatar_size, avatar_size), 0)
    ImageDraw.Draw(avatar_mask).ellipse((0, 0, avatar_size - 1, avatar_size - 1), fill=255)
    avatar.putalpha(avatar_mask)
    canvas.alpha_composite(avatar, (38, 34))

    draw = ImageDraw.Draw(canvas)
    name_size = 27
    name_lines = _wrap_rich(sender_name, name_size, 360, cache)
    while len(name_lines) > 1 and name_size > 20:
        name_size -= 1
        name_lines = _wrap_rich(sender_name, name_size, 360, cache)
    _draw_rich_line(draw, (126, 48), name_lines[0], name_size, TEXT_PRIMARY, cache, canvas)
    subtitle = _clean_quote_text(sender_subtitle or "Telegram message")[:40]
    draw.text((126, 86), subtitle, fill=TEXT_MUTED,
              font=_script_font("A", 17, cache))

    y = 122
    if preview:
        draw.rounded_rectangle((36, y, 476, y + 58), radius=14, fill=REPLY_BUBBLE)
        draw.rounded_rectangle((36, y, 41, y + 58), radius=2, fill=(129, 145, 170, 255))
        preview_lines = _wrap_rich(preview, 18, 405, cache)[:2]
        for idx, line in enumerate(preview_lines):
            _draw_rich_line(draw, (54, y + 8 + idx * 22), line, 18,
                            (190, 198, 211, 255), cache, canvas)
        y += 70

    if photo_bytes:
        try:
            with Image.open(io.BytesIO(photo_bytes)) as source:
                source.load()
                photo = ImageOps.contain(source.convert("RGB"), (420, 178),
                                         method=Image.Resampling.LANCZOS)
            photo_layer = Image.new("RGBA", (420, 178), (35, 39, 49, 255))
            photo_layer.alpha_composite(photo.convert("RGBA"),
                                        ((420 - photo.width) // 2, (178 - photo.height) // 2))
            photo_mask = Image.new("L", (420, 178), 0)
            ImageDraw.Draw(photo_mask).rounded_rectangle((0, 0, 419, 177),
                                                          radius=18, fill=255)
            photo_layer.putalpha(photo_mask)
            canvas.alpha_composite(photo_layer, (46, y))
            y += 190
        except (OSError, ValueError) as exc:
            raise ValueError("The replied photo could not be decoded") from exc

    body = body or ("Photo" if photo_bytes else "Shared a media message")
    # Compact Baka-style quote typography: keep the message deliberately small,
    # centered, and readable instead of stretching a short message across the card.
    available_h = max(34, 476 - (y + 6))
    font_size = 18
    lines = _wrap_rich(body, font_size, 420, cache)
    while font_size > 14 and (
        len(lines) > MAX_QUOTE_LINES or len(lines) * (font_size + 7) > available_h
    ):
        font_size -= 1
        lines = _wrap_rich(body, font_size, 420, cache)
    line_height = font_size + 7
    max_lines = min(MAX_QUOTE_LINES, max(1, available_h // line_height))
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        last = lines[-1]
        while last and _line_width(_clusters(last + "…"), font_size, cache) > 420:
            last = last[:-1]
        lines[-1] = last.rstrip() + "…"

    block_height = len(lines) * line_height
    body_y = y + max(0, (available_h - block_height) // 2)
    emoji_layer = canvas
    for line in lines:
        line_width = _line_width(_clusters(line), font_size, cache)
        line_x = max(46, (512 - line_width) / 2)
        _draw_rich_line(draw, (line_x, body_y + 3), line, font_size,
                        text_color or TEXT_PRIMARY, cache, emoji_layer)
        body_y += line_height

    output = io.BytesIO()
    canvas.save(output, "WEBP", quality=88, method=6)
    data = output.getvalue()
    if len(data) > MAX_STICKER_BYTES:
        output = io.BytesIO()
        canvas.save(output, "WEBP", quality=72, method=6)
        data = output.getvalue()
    if len(data) > MAX_STICKER_BYTES:
        raise ValueError("Rendered sticker exceeds Telegram's 512 KB static sticker limit")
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
                                gradient_colors=gradient_colors)
