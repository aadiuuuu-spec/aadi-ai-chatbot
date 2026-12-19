"""Sam Sticker Studio: quick text stickers, photo conversion and personal packs."""
import asyncio
import io
import inspect
import json
import random
import re
import logging
import os
import time
import shutil
from types import SimpleNamespace
from PIL import Image, ImageDraw, ImageFont, ImageOps
from telegram import (
    InputSticker, InlineKeyboardButton, InlineKeyboardMarkup, BotCommand,
    BotCommandScopeDefault, BotCommandScopeAllPrivateChats,
    BotCommandScopeAllGroupChats,
)
from telegram.ext import CommandHandler
from telegram.error import BadRequest, NetworkError, RetryAfter, TimedOut
from command_utils import telegram_error_message
from ui.render import render_quote_sticker as render_quote_card, render_quote_sticker, render_meme_image
from ui.theme import SOLID_COLORS

log = logging.getLogger("sam.stickers")

COLORS = {name: color[:3] for name, color in SOLID_COLORS.items()}
DEFAULT_COLORS = [(94, 82, 220), (236, 92, 150)]
QUOTE_AVATAR_CACHE_TTL_SECONDS = 300
QUOTE_SENDER_COLOR_CACHE_TTL_SECONDS = 1800


def _font(size):
    for name in ("DejaVuSans-Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except Exception:
            pass
    return ImageFont.load_default()


def _gradient(size, colors):
    w, h = size
    image = Image.new("RGB", size)
    px = image.load()
    stops = colors or DEFAULT_COLORS
    for x in range(w):
        p = x / max(1, w - 1) * (len(stops) - 1)
        i = min(int(p), len(stops) - 2) if len(stops) > 1 else 0
        t = p - i if len(stops) > 1 else 0
        a, b = stops[i], stops[min(i + 1, len(stops) - 1)]
        c = tuple(int(a[k] * (1 - t) + b[k] * t) for k in range(3))
        for y in range(h):
            px[x, y] = c
    return image


def _wrap(draw, text, font, max_width):
    words = []
    for word in text.split():
        chunk = ""
        for char in word:
            candidate = chunk + char
            if chunk and draw.textbbox((0, 0), candidate, font=font)[2] > max_width:
                words.append(chunk); chunk = char
            else: chunk = candidate
        if chunk: words.append(chunk)
    lines, current = [], ""
    for word in words:
        candidate = (current + " " + word).strip()
        if draw.textbbox((0, 0), candidate, font=font)[2] <= max_width: current = candidate
        else:
            if current: lines.append(current)
            current = word
    if current: lines.append(current)
    return lines


def render_text_sticker(text, colors=None, rounded=False):
    text = (text or "").strip()[:180]
    if not text:
        raise ValueError("Text is empty")
    im = _gradient((512, 512), colors or DEFAULT_COLORS).convert("RGBA")
    if rounded:
        mask = Image.new("L", (512, 512), 0)
        md = ImageDraw.Draw(mask)
        md.rounded_rectangle((12, 12, 500, 500), radius=112, fill=255)
        im.putalpha(mask)
    draw = ImageDraw.Draw(im)
    # /q pink text stickers use a light solid fill; choose foreground from
    # the same luminance rule as quote cards, accepting RGB or RGBA colors.
    stops = colors or DEFAULT_COLORS
    average_luminance = sum(
        0.299 * color[0] + 0.587 * color[1] + 0.114 * color[2]
        for color in stops
    ) / len(stops)
    text_fill = (24, 27, 35, 255) if average_luminance > 160 else (255, 255, 255, 255)
    font_size = 76 if len(text) < 18 else 60 if len(text) < 38 else 46
    font = _font(font_size)
    lines = _wrap(draw, text, font, 420)
    while font_size > 28 and any(draw.textbbox((0, 0), line, font=font)[2] > 420 for line in lines):
        font_size -= 3
        font = _font(font_size)
        lines = _wrap(draw, text, font, 420)
    line_heights = [draw.textbbox((0, 0), line, font=font)[3] - draw.textbbox((0, 0), line, font=font)[1] for line in lines]
    total_h = sum(line_heights) + max(0, len(lines) - 1) * 14
    y = (512 - total_h) / 2
    for line, height in zip(lines, line_heights):
        box = draw.textbbox((0, 0), line, font=font, stroke_width=3)
        x = (512 - (box[2] - box[0])) / 2
        draw.text((x, y), line, font=font, fill=text_fill, stroke_width=0)
        y += height + 14
    out = io.BytesIO()
    im.save(out, "WEBP", quality=88, method=6)
    data = out.getvalue()
    if len(data) > 512 * 1024:
        out = io.BytesIO()
        im.save(out, "WEBP", quality=72, method=4)
        data = out.getvalue()
    return data


def _color_args(args):
    if not args:
        return DEFAULT_COLORS, False, ""
    if args[0].lower() == "r":
        return DEFAULT_COLORS, True, " ".join(args[1:])
    names, index = [], 0
    while index < len(args):
        token = args[index].strip().lower()
        if token in {",", "and"} and names:
            index += 1
            continue
        parts = [part for part in token.split(",") if part]
        if parts and all(part in COLORS for part in parts):
            names.extend(parts)
            index += 1
            continue
        break
    if names:
        return [COLORS[name] for name in names[:5]], False, " ".join(args[index:]).strip(" ,")
    return DEFAULT_COLORS, False, " ".join(args)



async def _telegram_file_bytes(context, file_id, *, timeout=15, max_bytes=20 * 1024 * 1024):
    """Download a Telegram file with bounded retries, timeout and size checks."""
    for attempt in range(2):
        try:
            tg_file = await asyncio.wait_for(context.bot.get_file(file_id), timeout=timeout)
            file_size = getattr(tg_file, "file_size", None)
            if file_size and file_size > max_bytes:
                raise ValueError("download: media exceeds the Q processing limit")
            payload = await asyncio.wait_for(tg_file.download_as_bytearray(), timeout=timeout)
            data = bytes(payload)
            if len(data) > max_bytes:
                raise ValueError("download: media exceeds the Q processing limit")
            if not data:
                raise ValueError("download: Telegram returned an empty file")
            return data
        except ValueError:
            raise
        except (TimedOut, NetworkError, RetryAfter, asyncio.TimeoutError) as exc:
            if attempt:
                log.exception("Q stage=download failed for Telegram file")
                raise
            delay = min(max(float(getattr(exc, "retry_after", 0.4)), 0.2), 2.0)
            await asyncio.sleep(delay)


async def _quote_avatar_bytes(context, sender):
    """Best-effort avatar fetch; avatar errors never block quote generation."""
    if not sender:
        return None
    cache = getattr(context, "bot_data", None)
    if cache is None:
        cache = {}
        context.bot_data = cache
    cache = cache.setdefault("quote_avatar_cache", {})
    key = f"user:{sender.id}"
    cached = cache.get(key)
    if cached and time.time() - cached[0] < QUOTE_AVATAR_CACHE_TTL_SECONDS:
        return cached[1]
    try:
        photos = await asyncio.wait_for(
            context.bot.get_user_profile_photos(user_id=sender.id, limit=1), timeout=10
        )
        if not photos.total_count or not photos.photos:
            return None
        data = await _telegram_file_bytes(context, photos.photos[0][-1].file_id, timeout=10)
        if data:
            if len(cache) >= 256:
                cache.pop(next(iter(cache)))
            cache[key] = (time.time(), data)
        return data
    except Exception:
        log.warning("Q stage=avatar unavailable; using initials fallback", exc_info=True)
        return None


# Telegram accent colours are available on ChatFullInfo (getChat), not on the
# ordinary User object delivered with a group message. A lookup is best-effort:
# users who have never opened a private chat with the bot may not be resolvable.
_TELEGRAM_ACCENT_FALLBACKS = {
    # (dark-theme foreground, light-theme foreground) for Telegram's basic
    # theme-customisable accent IDs. Explicit server palette data wins below.
    0: ((239, 103, 111), (190, 45, 54)),
    1: ((244, 165, 83), (184, 91, 28)),
    2: ((192, 139, 244), (119, 61, 176)),
    3: ((95, 205, 145), (36, 133, 79)),
    4: ((91, 211, 225), (20, 130, 150)),
    5: ((113, 174, 246), (43, 101, 176)),
    6: ((242, 139, 183), (178, 58, 112)),
}


def _telegram_rgb(value):
    """Convert Telegram's packed 0xRRGGBB integer to an RGBA tuple."""
    try:
        packed = int(value)
    except (TypeError, ValueError):
        return None
    if not 0 <= packed <= 0xFFFFFF:
        return None
    return ((packed >> 16) & 255, (packed >> 8) & 255, packed & 255, 255)


def _accent_color_from_id(color_id, *, light_bubble=False):
    """Resolve Telegram profile accent IDs using light/dark contrast palettes."""
    light = {0:(204,80,73),1:(214,119,34),2:(149,92,219),3:(64,169,32),4:(48,158,186),5:(54,138,209),6:(199,80,139),7:(225,80,82),8:(224,128,43),9:(160,95,243),10:(39,169,16),11:(39,172,206),12:(51,145,212),13:(221,67,113),14:(36,123,237),15:(214,119,34),16:(23,158,66),17:(40,148,175),18:(12,154,179),19:(119,87,214),20:(21,133,207)}
    dark = {0:(255,142,134),1:(255,163,87),2:(177,143,255),3:(77,214,191),4:(69,232,209),5:(122,201,255),6:(255,127,213),7:(255,147,128),8:(236,176,78),9:(198,151,255),10:(167,235,110),11:(64,216,208),12:(82,191,255),13:(255,134,166),14:(63,162,254),15:(255,144,94),16:(102,211,100),17:(34,188,226),18:(34,188,226),19:(151,145,255),20:(61,166,235)}
    color = (light if light_bubble else dark).get(color_id)
    return (*color, 255) if color else None


async def _quote_sender_color(context, sender, bubble_color=None):
    """Fetch Telegram's sender-name accent colour when Bot API exposes it."""
    sender_id = getattr(sender, "id", None) if sender else None
    if not sender_id:
        return None
    is_light_bubble = False
    if bubble_color:
        is_light_bubble = (
            0.299 * bubble_color[0] + 0.587 * bubble_color[1] + 0.114 * bubble_color[2]
        ) > 160

    # Newer Telegram gift palettes are the most precise name/reply colour data.
    info = None
    cache = getattr(context, "bot_data", None)
    if cache is None:
        cache = {}
        context.bot_data = cache
    color_cache = cache.setdefault("quote_sender_color_cache", {})
    cached = color_cache.get(int(sender_id))
    if cached and time.time() - cached[0] < QUOTE_AVATAR_CACHE_TTL_SECONDS:
        info = cached[1]
    else:
        try:
            info = await asyncio.wait_for(
                context.bot.get_chat(chat_id=sender_id), timeout=4,
            )
            if len(color_cache) >= 256:
                color_cache.pop(next(iter(color_cache)))
            color_cache[int(sender_id)] = (time.time(), info)
        except Exception as exc:
            log.debug("Q stage=sender_color unavailable user_id=%s: %s", sender_id, exc)
            return None

    gift = getattr(info, "unique_gift_colors", None)
    if gift:
        field = "light_theme_main_color" if is_light_bubble else "dark_theme_main_color"
        color = _telegram_rgb(getattr(gift, field, None))
        if color:
            return color
    accent_id = getattr(info, "accent_color_id", None)
    if accent_id is None:
        accent_id = getattr(sender, "accent_color_id", None)
    if accent_id is not None:
        return _accent_color_from_id(int(accent_id), light_bubble=is_light_bubble)
    return None


def _parse_q_options(args):
    """Parse safe quote options, including a bounded group message range."""
    if isinstance(args, str):
        tokens = args.strip().lower().split()
    else:
        tokens = [part for value in (args or []) for part in str(value).strip().lower().split()]

    aliases = {
        "r": "r", "reply": "r", "p": "p", "png": "p",
        "i": "i", "img": "i", "c": "c", "crop": "c",
        "anon": "anon", "hidden": "anon",
    }
    parsed_flags, scale_tokens, count_tokens, colors = set(), [], [], []
    for token in tokens:
        if token in aliases:
            flag = aliases[token]
            if flag in parsed_flags:
                raise ValueError("Unsupported Q options")
            parsed_flags.add(flag)
        elif len(token) > 1 and all(char in "rpic" for char in token):
            if len(set(token)) != len(token) or any(char in parsed_flags for char in token):
                raise ValueError("Unsupported Q options")
            parsed_flags.update(token)
        elif token.startswith("s") and len(token) > 1:
            try:
                float(token[1:])
            except ValueError:
                raise ValueError("Unsupported Q options")
            scale_tokens.append(token)
        elif re.fullmatch(r"[0-9]+", token):
            count_tokens.append(token)
        elif token == "random" or token in COLORS or re.fullmatch(r"#[0-9a-f]{6}", token):
            colors.append(token)
        else:
            raise ValueError("Unsupported Q options")
    if len(scale_tokens) > 1 or len(count_tokens) > 1 or len(colors) > 1:
        raise ValueError("Unsupported Q options")
    if "p" in parsed_flags and "i" in parsed_flags:
        raise ValueError("Choose either PNG photo (p) or PNG document (i), not both.")

    count = int(count_tokens[0]) if count_tokens else 1
    if not 1 <= count <= 10:
        raise ValueError("Quote message count must be between 1 and 10.")
    scale = float(scale_tokens[0][1:]) if scale_tokens else 1.0
    if not 0.5 <= scale <= 2.0:
        raise ValueError("Quote scale must be between s0.5 and s2.")
    bubble_color = None
    if colors:
        color = colors[0]
        if color == "random":
            bubble_color = tuple(random.choice(list(COLORS.values()))) + (255,)
        elif color in COLORS:
            bubble_color = tuple(COLORS[color]) + (255,)
        else:
            bubble_color = tuple(int(color[index:index + 2], 16) for index in (1, 3, 5)) + (255,)
    return {
        "include_reply_preview": "r" in parsed_flags,
        "bubble_color": bubble_color,
        "output": "photo" if "p" in parsed_flags else "document" if "i" in parsed_flags else "sticker",
        "crop_media": "c" in parsed_flags,
        "anonymize": "anon" in parsed_flags,
        "scale": scale,
        "count": count,
    }


def _parse_q_text_args(args):
    """Parse /q text mode without changing the reply-quote option parser."""
    if isinstance(args, str):
        tokens = args.strip().split()
    else:
        tokens = [part for value in (args or []) for part in str(value).strip().split()]
    if not tokens:
        return None

    # These are quote-output modifiers and only make sense on a replied message.
    if tokens[0].lower() in {"p", "i", "c", "anon"} or re.fullmatch(
        r"s(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)", tokens[0].lower()
    ):
        raise ValueError("Reply to a message to use quote output options")

    colors, rounded, text = _color_args(tokens)
    if not text:
        raise ValueError("Text is required after the color option")
    return colors, rounded, text

def _parse_q_args(args):
    """Backward-compatible parser for reply context and one named bubble colour."""
    options = _parse_q_options(args)
    return options["include_reply_preview"], options["bubble_color"]


def _scale_quote_webp(webp_data, scale=1.0):
    """Scale the visible quote content while keeping a centered 512px canvas."""
    if scale == 1.0:
        return webp_data
    try:
        with Image.open(io.BytesIO(webp_data)) as source:
            source.load()
            image = source.convert("RGBA")
            bounds = image.getchannel("A").getbbox()
            if not bounds:
                return webp_data
            content = image.crop(bounds)
            width, height = content.size
            factor = min(scale, 480 / max(width, height))
            size = (max(1, round(width * factor)), max(1, round(height * factor)))
            content = content.resize(size, Image.Resampling.LANCZOS)
            canvas = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
            canvas.alpha_composite(content, ((512 - size[0]) // 2, (512 - size[1]) // 2))
            output = io.BytesIO()
            canvas.save(output, format="WEBP", quality=88, method=6)
            data = output.getvalue()
            if len(data) > 512 * 1024:
                output = io.BytesIO()
                canvas.save(output, format="WEBP", quality=72, method=6)
                data = output.getvalue()
            if len(data) > 512 * 1024:
                raise ValueError("size_limit: scaled quote exceeds Telegram's 512 KB limit")
            return data
    except (OSError, ValueError) as exc:
        if isinstance(exc, ValueError) and str(exc).startswith("size_limit:"):
            raise
        raise ValueError("scale: quote image could not be resized") from exc


def _quote_png_bytes(webp_data):
    """Convert a generated WEBP quote into a PNG for photo/document output."""
    try:
        with Image.open(io.BytesIO(webp_data)) as source:
            source.load()
            output = io.BytesIO()
            source.convert("RGBA").save(output, format="PNG", optimize=True)
            return output.getvalue()
    except (OSError, ValueError) as exc:
        raise ValueError("png_encode: quote image conversion failed") from exc


def _gif_first_frame(raw):
    """Decode the first frame of an actual GIF without requiring FFmpeg."""
    if not raw.startswith((b"GIF87a", b"GIF89a")):
        return None
    try:
        with Image.open(io.BytesIO(raw)) as source:
            source.seek(0)
            source.load()
            frame = source.convert("RGBA")
            output = io.BytesIO()
            frame.save(output, format="PNG")
            return output.getvalue()
    except Exception as exc:
        raise ValueError("decode: GIF frame extraction failed") from exc


async def _extract_video_frame(raw):
    """Extract one real frame; use Pillow for GIF and FFmpeg for video containers."""
    gif_frame = _gif_first_frame(raw)
    if gif_frame:
        return gif_frame
    ffmpeg = shutil.which("ffmpeg")
    log.info("Q stage=decode decoder=ffmpeg available=%s", bool(ffmpeg))
    if not ffmpeg:
        raise ValueError("decode: FFmpeg is unavailable for this video format")
    try:
        process = await asyncio.create_subprocess_exec(
            ffmpeg, "-hide_banner", "-loglevel", "error", "-i", "pipe:0",
            "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "pipe:1",
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(process.communicate(raw), timeout=15)
    except asyncio.TimeoutError as exc:
        process.kill()
        await process.communicate()
        raise ValueError("decode: video frame extraction timed out") from exc
    except Exception as exc:
        raise ValueError("decode: video frame extraction could not start") from exc
    if process.returncode != 0 or not stdout:
        detail = stderr.decode("utf-8", "replace")[-300:]
        log.warning("Q stage=decode FFmpeg frame extraction failed: %s", detail)
        raise ValueError("decode: no readable video frame could be extracted")
    if len(stdout) > 10 * 1024 * 1024:
        raise ValueError("decode: extracted video frame exceeds the processing limit")
    return stdout


def _message_sender_details(message):
    """Resolve original author first, including modern and legacy forwards."""
    origin = getattr(message, "forward_origin", None)
    origin_type = getattr(origin, "type", None)
    if origin_type == "user":
        forwarded = getattr(origin, "sender_user", None)
        if forwarded:
            return forwarded, getattr(forwarded, "full_name", None) or getattr(forwarded, "first_name", None) or "Forwarded user"
    if origin_type == "hidden_user":
        return None, getattr(origin, "sender_user_name", None) or "Hidden sender"
    if origin_type == "chat":
        forwarded = getattr(origin, "sender_chat", None)
        if forwarded:
            return None, getattr(forwarded, "title", None) or "Forwarded chat"
    if origin_type == "channel":
        forwarded = getattr(origin, "chat", None)
        if forwarded:
            return None, getattr(forwarded, "title", None) or "Forwarded channel"
    forwarded = getattr(message, "forward_from", None)
    if forwarded:
        return forwarded, getattr(forwarded, "full_name", None) or "Forwarded user"
    hidden_forward = getattr(message, "forward_sender_name", None)
    if hidden_forward:
        return None, hidden_forward

    sender = getattr(message, "from_user", None)
    if sender:
        return sender, getattr(sender, "full_name", None) or getattr(sender, "first_name", None) or "Telegram User"
    sender_chat = getattr(message, "sender_chat", None)
    if sender_chat:
        return None, getattr(sender_chat, "title", None) or getattr(sender_chat, "username", None) or "Telegram Channel"
    return None, "Telegram User"


def _serialize_message_entities(entities):
    """Keep Telegram formatting metadata in a small renderer-safe shape."""
    output = []
    for entity in entities or ():
        if isinstance(entity, dict):
            data = entity
        else:
            try:
                data = entity.to_dict()
            except Exception:
                data = {key: getattr(entity, key, None) for key in (
                    "type", "offset", "length", "url", "language", "custom_emoji_id"
                )}
        if not isinstance(data, dict):
            continue
        kind, offset, length = data.get("type"), data.get("offset"), data.get("length")
        if not isinstance(kind, str) or not isinstance(offset, int) or not isinstance(length, int):
            continue
        item = {"type": kind, "offset": offset, "length": length}
        for key in ("url", "language", "custom_emoji_id"):
            if isinstance(data.get(key), str):
                item[key] = data[key]
        output.append(item)
    return output


def _shift_entity_offsets(entities, prefix):
    """Shift Telegram UTF-16 entity offsets after a sender label is prepended."""
    shift = len((prefix or "").encode("utf-16-le")) // 2
    return [dict(entity, offset=entity["offset"] + shift) for entity in entities or ()]


def extract_quote_payload(replied, include_reply_preview=False, anonymize=False):
    """Convert a Telegram message into a small, renderer-independent payload."""
    photo = getattr(replied, "photo", None)
    animation = getattr(replied, "animation", None)
    video = getattr(replied, "video", None)
    video_note = getattr(replied, "video_note", None)
    if photo:
        return {"kind": "photo", "photo_file_id": photo[-1].file_id, "image_only": True}
    if animation or video or video_note:
        media = animation or video or video_note
        thumbnail = getattr(media, "thumbnail", None) or getattr(media, "thumb", None)
        # Large media can exceed Telegram's cloud Bot API download limit. Prefer
        # its Telegram-generated thumbnail in that case instead of failing /q.
        file_size = getattr(media, "file_size", None)
        if thumbnail and file_size and file_size > 20 * 1024 * 1024:
            return {"kind": "photo", "photo_file_id": thumbnail.file_id, "image_only": True}
        return {
            "kind": "video", "media_file_id": media.file_id,
            "frame_only": True, "image_only": True,
        }

    sticker = getattr(replied, "sticker", None)
    if sticker:
        thumbnail = getattr(sticker, "thumbnail", None) or getattr(sticker, "thumb", None)
        is_animated = bool(getattr(sticker, "is_animated", False))
        is_video_sticker = bool(getattr(sticker, "is_video", False))
        if is_animated or is_video_sticker:
            if thumbnail:
                return {"kind": "photo", "photo_file_id": thumbnail.file_id, "image_only": True}
            # TGS/WebM stickers are not directly decodable by Pillow.
        else:
            # Static Telegram stickers are WebP images and can be rendered as
            # image-only quote stickers without raster conversion elsewhere.
            return {"kind": "photo", "photo_file_id": sticker.file_id, "image_only": True}

    document = getattr(replied, "document", None)
    if document:
        mime_type = (getattr(document, "mime_type", None) or "").lower()
        file_name = (getattr(document, "file_name", None) or "").lower()
        image_extensions = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff")
        if mime_type.startswith("image/") or file_name.endswith(image_extensions):
            file_size = getattr(document, "file_size", None)
            if not file_size or file_size <= 20 * 1024 * 1024:
                return {"kind": "photo", "photo_file_id": document.file_id, "image_only": True}

    sender, resolved_sender_name = _message_sender_details(replied)
    is_caption = not bool(getattr(replied, "text", None))
    message_text = getattr(replied, "text", None) or getattr(replied, "caption", None) or ""
    entities = _serialize_message_entities(
        getattr(replied, "entities", None) if not is_caption
        else getattr(replied, "caption_entities", None)
    )
    if not message_text:
        if getattr(replied, "sticker", None):
            message_text = "Sent a sticker"
        elif getattr(replied, "voice", None):
            message_text = "Shared a voice message"
        elif getattr(replied, "audio", None):
            message_text = "Shared an audio file"
        elif getattr(replied, "document", None):
            message_text = "Shared a file"
        elif getattr(replied, "location", None) or getattr(replied, "venue", None):
            message_text = "Shared a location"
        elif getattr(replied, "contact", None):
            message_text = "Shared a contact"
        elif getattr(replied, "poll", None):
            message_text = "Shared a poll"
        else:
            message_text = "Shared a message"

    preview = ""
    reply_entities = []
    parent = getattr(replied, "reply_to_message", None)
    if include_reply_preview and parent:
        parent_is_caption = not bool(getattr(parent, "text", None))
        parent_text = getattr(parent, "text", None) or getattr(parent, "caption", None)
        preview_body = parent_text or ("Photo" if getattr(parent, "photo", None) else "Media message")
        parent_entities = _serialize_message_entities(
            getattr(parent, "entities", None) if not parent_is_caption
            else getattr(parent, "caption_entities", None)
        )
        _, parent_sender_name = _message_sender_details(parent)
        if parent_sender_name and not anonymize:
            prefix = f"{parent_sender_name}: "
            preview = prefix + preview_body
            reply_entities = _shift_entity_offsets(parent_entities, prefix)
        else:
            preview = preview_body
            reply_entities = parent_entities
    return {
        "kind": "text",
        "sender": None if anonymize else sender,
        "sender_name": "Anonymous" if anonymize else resolved_sender_name,
        "message_text": message_text,
        "entities": [] if anonymize else entities,
        "reply_preview": preview,
        "reply_entities": [] if anonymize else reply_entities,
    }


async def fetch_media_assets(context, payload):
    """Fetch only the assets required by the normalized Q payload."""
    kind = payload["kind"]
    if kind in {"photo", "video"}:
        file_id = payload.get("photo_file_id") or payload.get("media_file_id")
        try:
            raw = await _telegram_file_bytes(context, file_id)
        except Exception as exc:
            log.exception("Q stage=download %s asset fetch failed", kind)
            raise ValueError(f"download: Telegram {kind} download failed") from exc
        log.info("Q stage=download complete kind=%s bytes=%d", kind, len(raw))
        return {"media_bytes": raw}

    # Avatar retrieval is deliberately best-effort.
    avatar = await _quote_avatar_bytes(context, payload.get("sender"))
    log.info("Q stage=avatar complete available=%s", bool(avatar))
    return {"avatar_bytes": avatar}


def _stage_from_render_error(exc, default="render"):
    message = str(exc)
    if message.startswith(("image_decode:", "decode:")):
        return "decode"
    if message.startswith(("webp_encode:", "size_limit:")):
        return "webp_encode"
    return default


async def render_quote_output(payload, assets, bubble_color=None, crop_media=False, sender_color=None):
    """Render normalized Q payloads into a static 512px WEBP sticker."""
    kind = payload["kind"]
    if kind in {"photo", "video"}:
        if kind == "video":
            try:
                frame = await _extract_video_frame(assets["media_bytes"])
            except Exception as exc:
                log.exception("Q stage=decode video/GIF frame extraction failed")
                if isinstance(exc, ValueError) and str(exc).startswith("decode:"):
                    raise
                raise ValueError("decode: video/GIF frame could not be extracted") from exc
        else:
            frame = assets["media_bytes"]
        try:
            data = render_quote_card("", "", None, photo_bytes=frame, image_only=True, crop_media=crop_media)
        except Exception as exc:
            stage_name = _stage_from_render_error(exc)
            log.exception("Q stage=%s %s image rendering failed", stage_name, kind)
            raise ValueError(f"{stage_name}: {kind} image sticker generation failed") from exc
        log.info("Q stage=render complete kind=%s bytes=%d", kind, len(data))
        return data

    try:
        data = render_quote_card(
            payload["message_text"], payload["sender_name"], assets.get("avatar_bytes"),
            reply_preview=payload.get("reply_preview", ""), bubble_color=bubble_color,
            sender_color=sender_color, entities=payload.get("entities"),
            reply_entities=payload.get("reply_entities"),
        )
    except Exception as exc:
        stage_name = _stage_from_render_error(exc)
        log.exception("Q stage=%s text quote rendering failed", stage_name)
        raise ValueError(f"{stage_name}: text quote sticker generation failed") from exc
    log.info("Q stage=render complete kind=text bytes=%d", len(data))
    return data


QUOTE_API_DEFAULT = "https://quote.yuri.ly/generate.png"
QUOTE_API_TIMEOUT_SECONDS = 30
QUOTE_API_MAX_RESPONSE_BYTES = 8 * 1024 * 1024


def _aero_sender(message):
    """Build Aero/LyoSU-compatible sender fields from a Telegram message."""
    forward_user = getattr(message, "forward_origin", None)
    sender = getattr(message, "from_user", None)
    sender_chat = getattr(message, "sender_chat", None)
    sender_id = getattr(sender, "id", None) or getattr(sender_chat, "id", None) or 1
    sender_name = (
        getattr(sender, "full_name", None)
        or getattr(sender_chat, "title", None)
        or "Telegram User"
    )
    username = getattr(sender, "username", None) or getattr(sender_chat, "username", None) or ""
    # Telegram Bot API does not expose Pyrogram's small/big file-id pair in
    # User.photo. Keep this empty rather than sending an invalid avatar object.
    photo = {}
    origin_type = type(forward_user).__name__ if forward_user else ""
    if forward_user and origin_type == "MessageOriginUser":
        sender_id = getattr(getattr(forward_user, "sender_user", None), "id", sender_id)
        origin_user = getattr(forward_user, "sender_user", None)
        sender_name = getattr(origin_user, "full_name", sender_name)
        username = getattr(origin_user, "username", username) or ""
    elif forward_user and origin_type == "MessageOriginChat":
        origin_chat = getattr(forward_user, "sender_chat", None)
        sender_id = getattr(origin_chat, "id", sender_id)
        sender_name = getattr(origin_chat, "title", sender_name)
        username = getattr(origin_chat, "username", username) or ""
    elif forward_user and origin_type == "MessageOriginHiddenUser":
        sender_name = getattr(forward_user, "sender_user_name", None) or sender_name

    chat_type = getattr(getattr(message, "chat", None), "type", None)
    chat_type = getattr(chat_type, "value", None) or str(chat_type or "private").lower()
    return {
        "id": sender_id,
        "name": sender_name,
        "username": username,
        "type": chat_type,
        "photo": photo,
    }


def _aero_entities(message):
    """Translate Bot API entities to the quote API's compact entity schema."""
    entities = getattr(message, "entities", None) or getattr(message, "caption_entities", None) or []
    output = []
    for entity in entities:
        kind = getattr(getattr(entity, "type", None), "value", None) or str(getattr(entity, "type", ""))
        output.append({
            "type": str(kind).lower(),
            "offset": int(getattr(entity, "offset", 0)),
            "length": int(getattr(entity, "length", 0)),
        })
    return output


def _aero_quote_message(message, include_reply_preview=False, anonymize=False):
    sender = _aero_sender(message)
    if anonymize:
        sender["name"] = "Anonymous"
        sender["username"] = ""
        sender["id"] = 1
    text_value = getattr(message, "text", None) or getattr(message, "caption", None) or ""
    reply_data = {}
    parent = getattr(message, "reply_to_message", None)
    if include_reply_preview and parent:
        parent_sender = _aero_sender(parent)
        parent_text = getattr(parent, "text", None) or getattr(parent, "caption", None) or ""
        reply_data = {
            "name": "Anonymous" if anonymize else parent_sender["name"],
            "text": parent_text,
            "chatId": 1 if anonymize else parent_sender["id"],
        }
    return {
        "entities": _aero_entities(message),
        "chatId": sender["id"],
        "text": text_value,
        "avatar": True,
        "from": sender,
        "replyMessage": reply_data,
    }


async def _generate_aero_quote(message, *, include_reply_preview=False, anonymize=False, bubble_color=None):
    """Generate Aero-style quote artwork through the configured LyoSU API.

    A selected SAM colour is sent as an explicit HEX background. The default
    remains Aero's original dark purple when no colour option was requested.
    """
    import httpx

    endpoint = (os.getenv("QUOTE_API") or QUOTE_API_DEFAULT).strip()
    if not endpoint.startswith(("https://", "http://")):
        raise ValueError("quote_api: QUOTE_API must be an HTTP(S) URL")
    background = "#1b1429"
    if bubble_color is not None:
        rgb = tuple(int(channel) for channel in bubble_color[:3])
        if len(rgb) != 3 or any(channel < 0 or channel > 255 for channel in rgb):
            raise ValueError("quote_api: invalid bubble colour")
        background = "#{:02x}{:02x}{:02x}".format(*rgb)
    payload = {
        "type": "quote",
        "format": "png",
        "backgroundColor": background,
        "messages": [_aero_quote_message(
            message, include_reply_preview=include_reply_preview,
            anonymize=anonymize,
        )],
    }
    timeout = httpx.Timeout(QUOTE_API_TIMEOUT_SECONDS, connect=10.0)
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        response = await client.post(endpoint, json=payload)
        response.raise_for_status()
        image_bytes = response.content
    if not image_bytes or len(image_bytes) > QUOTE_API_MAX_RESPONSE_BYTES:
        raise ValueError("quote_api: API returned an empty or oversized image")
    try:
        with Image.open(io.BytesIO(image_bytes)) as source:
            source.load()
            if source.format != "PNG":
                raise ValueError("quote_api: API response was not PNG")
            image = source.convert("RGBA")
        output = io.BytesIO()
        image.save(output, "WEBP", quality=92, method=6)
        sticker = output.getvalue()
    except (OSError, ValueError) as exc:
        raise ValueError("quote_api: API returned an invalid image") from exc
    if len(sticker) > 512 * 1024:
        output = io.BytesIO()
        image.save(output, "WEBP", quality=78, method=4)
        sticker = output.getvalue()
    if len(sticker) > 512 * 1024:
        raise ValueError("quote_api: generated sticker exceeds Telegram's 512 KB limit")
    return sticker


async def _make_quote_sticker(context, replied, include_reply_preview=False, bubble_color=None, crop_media=False, anonymize=False, scale=1.0):
    """Run the Q payload -> assets -> renderer pipeline."""
    payload = extract_quote_payload(replied, include_reply_preview=include_reply_preview, anonymize=anonymize)
    log.info("Q stage=payload normalized kind=%s", payload["kind"])
    if payload["kind"] == "text":
        try:
            data = await _generate_aero_quote(
                replied, include_reply_preview=include_reply_preview,
                anonymize=anonymize, bubble_color=bubble_color,
            )
            log.info("Q stage=aero_api success bytes=%d", len(data))
            return _scale_quote_webp(data, scale)
        except Exception:
            log.exception("Q stage=aero_api failed; using local renderer fallback")
    assets = await fetch_media_assets(context, payload)
    sender_color = await _quote_sender_color(context, payload.get("sender"), bubble_color)
    data = await render_quote_output(
        payload, assets, bubble_color, crop_media=crop_media,
        sender_color=sender_color,
    )
    return _scale_quote_webp(data, scale)


async def _send_q_message(context, msg, reply_method, *args, **kwargs):
    """Try a normal reply, then fall back to a standalone chat message if its target vanished."""
    try:
        return await getattr(msg, reply_method)(*args, **kwargs)
    except Exception as exc:
        from telegram.error import BadRequest
        detail = str(exc).lower()
        missing_reply = (
            "message to be replied not found" in detail
            or "reply message not found" in detail
            or "replied message not found" in detail
        )
        if not isinstance(exc, BadRequest) or not missing_reply:
            raise
        method_map = {
            "reply_text": ("send_message", "text"),
            "reply_sticker": ("send_sticker", "sticker"),
            "reply_photo": ("send_photo", "photo"),
            "reply_document": ("send_document", "document"),
        }
        method, payload_key = method_map[reply_method]
        payload = dict(kwargs)
        if args:
            payload[payload_key] = args[0]
        return await getattr(context.bot, method)(chat_id=msg.chat_id, **payload)


def _qr_forward_args(args):
    """Force reply-preview mode while preserving every supported /q option."""
    tokens = [str(part).strip() for part in (args or []) if str(part).strip()]
    forwarded = []
    for token in tokens:
        lowered = token.lower()
        if lowered in {"r", "reply"}:
            continue
        # /qr already forces the reply flag; retain any other combined flags
        # such as /qr rp red as /q r p red.
        if len(lowered) > 1 and all(char in "rpic" for char in lowered) and "r" in lowered:
            remaining = lowered.replace("r", "")
            if remaining:
                forwarded.append(remaining)
            continue
        forwarded.append(token)
    return ["r", *forwarded]


async def qr_command(update, context):
    """Reply-only /q alias; force nested reply preview and preserve colour/options."""
    message = getattr(update, "effective_message", None)
    if message:
        log.info(
            "QR stage=received update_id=%s chat_id=%s message_id=%s reply_to=%s user_id=%s",
            getattr(update, "update_id", None),
            getattr(getattr(message, "chat", None), "id", None),
            getattr(message, "message_id", None),
            getattr(getattr(message, "reply_to_message", None), "message_id", None),
            getattr(getattr(update, "effective_user", None), "id", None),
        )
    if not message or not getattr(message, "reply_to_message", None):
        if message:
            return await _send_q_message(
                context, message, "reply_text",
                "Reply to a message with /qr to create its quote sticker."
            )
        return
    try:
        args = _qr_forward_args(getattr(context, "args", None))
        return await q_command(update, context, _args=args)
    except Exception:
        log.exception("QR stage=dispatch unexpected failure")
        return await _send_q_message(
            context, message, "reply_text",
            "Quote sticker could not be created. Please try replying to a text or photo message again."
        )


def _hydrate_quote_from_history(replied, chat_id, lookup, *, include_parent=False):
    """Overlay retained text/sender metadata and hydrate a nested parent from DB."""
    if not replied or chat_id is None or not lookup:
        return replied

    def merge(message, row, parent=None):
        if not row:
            return message
        existing_sender = getattr(message, "from_user", None)
        sender_id = row.get("user_id") or getattr(existing_sender, "id", None)
        sender_name = row.get("name") or getattr(existing_sender, "full_name", None) or "Telegram User"
        sender = SimpleNamespace(
            id=sender_id, full_name=sender_name, first_name=sender_name,
            is_bot=False, username=getattr(existing_sender, "username", None),
        )
        try:
            retained_entities = json.loads(row.get("entities_json") or "[]")
        except (TypeError, ValueError):
            retained_entities = []
        try:
            forward_metadata = json.loads(row.get("forward_metadata_json") or "{}")
        except (TypeError, ValueError):
            forward_metadata = {}

        def as_namespace(value):
            if isinstance(value, dict):
                return SimpleNamespace(**{
                    key: as_namespace(item) for key, item in value.items()
                })
            if isinstance(value, list):
                return [as_namespace(item) for item in value]
            return value

        def forward_value(field):
            live_value = getattr(message, field, None)
            if live_value is not None:
                return live_value
            return as_namespace(forward_metadata.get(field))

        values = {
            "message_id": row.get("msg_id") or getattr(message, "message_id", None),
            "from_user": sender,
            # Prefer Telegram's live objects, otherwise rebuild the stored
            # forward attribution so history-only quote previews retain it.
            "forward_origin": forward_value("forward_origin"),
            "forward_from": forward_value("forward_from"),
            "forward_from_chat": forward_value("forward_from_chat"),
            "forward_sender_name": forward_value("forward_sender_name"),
            "forward_date": forward_value("forward_date"),
            "sender_chat": forward_value("sender_chat"),
            "is_automatic_forward": forward_value("is_automatic_forward"),
            "text": row.get("text") or getattr(message, "text", None) or "",
            "entities": retained_entities or getattr(message, "entities", None),
            "caption_entities": retained_entities or getattr(message, "caption_entities", None),
            "caption": getattr(message, "caption", None),
            "photo": getattr(message, "photo", None),
            "animation": getattr(message, "animation", None),
            "video": getattr(message, "video", None),
            "video_note": getattr(message, "video_note", None),
            "sticker": getattr(message, "sticker", None),
            "voice": getattr(message, "voice", None),
            "audio": getattr(message, "audio", None),
            "document": getattr(message, "document", None),
            "location": getattr(message, "location", None),
            "venue": getattr(message, "venue", None),
            "contact": getattr(message, "contact", None),
            "poll": getattr(message, "poll", None),
            "reply_to_message": parent if parent is not None else getattr(message, "reply_to_message", None),
        }
        return SimpleNamespace(**values)

    target_id = getattr(replied, "message_id", None)
    target_row = lookup(chat_id, target_id) if target_id is not None else None
    if not target_row:
        return replied
    parent = getattr(replied, "reply_to_message", None)
    if include_parent:
        parent_id = target_row.get("reply_to_id")
        parent_row = lookup(chat_id, parent_id) if parent_id is not None else None
        if parent_row:
            parent = merge(parent or SimpleNamespace(message_id=parent_id), parent_row)
    return merge(replied, target_row, parent if include_parent else None)


def _lookup_group_message(chat_id, message_id):
    try:
        from bot import get_group_message
        return get_group_message(chat_id, message_id)
    except Exception:
        log.exception("Q stage=history lookup failed")
        return None


def _lookup_group_messages(chat_id, message_id, count):
    try:
        from bot import get_group_messages_before
        return get_group_messages_before(chat_id, message_id, count)
    except Exception:
        log.exception("Q stage=multi_history lookup failed")
        return []


def _multi_message_quote_text(rows, anonymize=False):
    """Build a bounded transcript from retained group messages."""
    parts = []
    for row in rows:
        name = "Anonymous" if anonymize else (row.get("name") or "Unknown")
        body = (row.get("text") or "").strip() or "[Media message]"
        parts.append(f"{name}: {body}")
    # Use actual line breaks so each speaker is laid out as a separate paragraph.
    joined = "\n\n".join(parts)
    return joined[:1000]


async def q_command(update, context, *, _args=None):
    """Create a text sticker or quote a replied message; never auto-save.

    _args is used by /qr to force reply-quote mode while preserving user options.
    """
    msg, user = update.effective_message, update.effective_user
    if not msg:
        return
    log.info(
        "SAM command received name=q update_id=%s chat_id=%s message_id=%s reply_to=%s user_id=%s",
        getattr(update, "update_id", None), getattr(getattr(msg, "chat", None), "id", None),
        getattr(msg, "message_id", None),
        getattr(getattr(msg, "reply_to_message", None), "message_id", None),
        getattr(user, "id", None),
    )
    args = (getattr(context, "args", None) or []) if _args is None else list(_args)
    replied = getattr(msg, "reply_to_message", None)

    # No reply means text-sticker mode. Keep quote-only modifiers out of this path.
    if not replied:
        try:
            parsed = _parse_q_text_args(args)
        except ValueError as exc:
            return await _send_q_message(context, msg, "reply_text", str(exc) + ". Reply to a message to use quote options.")
        if not parsed:
            return await _send_q_message(
                context, msg, "reply_text",
                "Create a text sticker with /q Hello.\n"
                "Examples: /q red Hello, /q blue Hello, /q red,blue,green Hello.\n"
                "Reply to a message with /q for a quote sticker."
            )
        colors, rounded, text = parsed
        try:
            data = render_text_sticker(text, colors=colors, rounded=rounded)
        except Exception:
            log.exception("Q stage=text_sticker render failed")
            await _send_q_message(context, msg, "reply_text", "Text sticker could not be created. Try shorter text.")
            return

        try:
            await _send_q_message(context, msg, "reply_sticker", data, emoji="✨")
            log.info("Q stage=text_sticker success chars=%d bytes=%d", len(text), len(data))
        except Exception:
            # Do not send a second response after an ambiguous delivery failure:
            # Telegram may have accepted the sticker before the connection timed out.
            log.exception("Q stage=text_sticker delivery failed; outcome may be unknown")
        return

    log.info("Q stage=command received")
    try:
        options = _parse_q_options(args)
    except ValueError:
        return await _send_q_message(
            context, msg, "reply_text",
            "Use /q [count 2–10] [r|reply] [colour|#RRGGBB|random] [p|png|i|img] [c|crop] [anon] [s0.5–s2].\n"
            "Examples: /q pink, /q r pink, /q white rp, /q random, /q #cbafff, /q p, /q i, /q c, /q s1.5.\n"
            "Colours: " + ", ".join(sorted(set(COLORS))) + "."
        )

    include_reply_preview = options["include_reply_preview"]
    if options.get("count", 1) > 1:
        chat = getattr(msg, "chat", None)
        if not chat or getattr(chat, "type", None) not in ("group", "supergroup"):
            return await _send_q_message(
                context, msg, "reply_text",
                "Multi-message quotes are available in groups only. Reply to a group message and use /q 3."
            )
        rows = _lookup_group_messages(
            getattr(chat, "id", None), getattr(replied, "message_id", None),
            options["count"],
        )
        target_message_id = getattr(replied, "message_id", None)
        if (
            len(rows) != options["count"]
            or not rows
            or int(rows[-1].get("msg_id", -1)) != int(target_message_id or -2)
        ):
            return await _send_q_message(
                context, msg, "reply_text",
                f"Could not find the replied message and {options['count'] - 1} earlier messages "
                "in SAM's retained seven-day group history. Try a smaller number or a newer message."
            )
        transcript = _multi_message_quote_text(rows, anonymize=options["anonymize"])
        preview = ""
        if include_reply_preview and rows[0].get("reply_to_id"):
            parent_row = _lookup_group_message(chat.id, rows[0]["reply_to_id"])
            if parent_row:
                parent_name = "Anonymous" if options["anonymize"] else (parent_row.get("name") or "Unknown")
                parent_text = (parent_row.get("text") or "").strip() or "[Media message]"
                preview = f"{parent_name}: {parent_text}"
        try:
            data = render_quote_card(
                transcript, "Anonymous" if options["anonymize"] else "Group conversation",
                reply_preview=preview, bubble_color=options["bubble_color"],
            )
            data = _scale_quote_webp(data, options["scale"])
            if options["output"] == "sticker":
                await _send_q_message(context, msg, "reply_sticker", data, emoji="💬")
            else:
                png = _quote_png_bytes(data)
                if options["output"] == "photo":
                    await _send_q_message(context, msg, "reply_photo", png)
                else:
                    await _send_q_message(context, msg, "reply_document", png, filename="quote.png")
        except Exception:
            log.exception("Q stage=multi_render failed")
            await _send_q_message(
                context, msg, "reply_text",
                "Multi-message quote could not be rendered. Try fewer messages or shorter text."
            )
        return

    replied = _hydrate_quote_from_history(
        replied, getattr(getattr(msg, "chat", None), "id", None),
        _lookup_group_message, include_parent=include_reply_preview,
    )
    if include_reply_preview and not getattr(replied, "reply_to_message", None):
        log.warning(
            "Q stage=reply_preview missing_parent chat_id=%s target_message_id=%s",
            getattr(getattr(msg, "chat", None), "id", None),
            getattr(replied, "message_id", None),
        )
        return await _send_q_message(
            context, msg, "reply_text",
            "Could not find the original parent message for this reply. "
            "SAM checked Telegram's reply data and its retained seven-day group history, "
            "so no plain /q sticker was generated. Try again after the original message "
            "has been captured in group history."
        )
    log.info(
        "Q stage=parser accepted reply_preview=%s output=%s crop=%s anonymize=%s",
        include_reply_preview, options["output"], options["crop_media"], options["anonymize"],
    )
    try:
        data = await _make_quote_sticker(
            context, replied, include_reply_preview=include_reply_preview,
            bubble_color=options["bubble_color"], crop_media=options["crop_media"],
            anonymize=options["anonymize"], scale=options["scale"],
        )
    except ValueError as exc:
        stage = str(exc).split(":", 1)[0]
        log.exception("Q stage=%s generation failed", stage)
        await _send_q_message(context, msg, "reply_text", f"Quote generation failed during {stage}. Check the replied media and try again.")
        return
    except Exception:
        log.exception("Q stage=render unexpected generation failure")
        await _send_q_message(context, msg, "reply_text", "Quote could not be rendered. Please try again.")
        return

    try:
        if options["output"] == "sticker":
            await _send_q_message(context, msg, "reply_sticker", data, emoji="💬")
            log.info("Q stage=reply_sticker success bytes=%d", len(data))
        else:
            png = _quote_png_bytes(data)
            if options["output"] == "photo":
                await _send_q_message(context, msg, "reply_photo", png)
                log.info("Q stage=reply_photo success bytes=%d", len(png))
            else:
                await _send_q_message(context, msg, "reply_document", png, filename="quote.png")
                log.info("Q stage=reply_document success bytes=%d", len(png))
    except Exception:
        # Delivery failures can be ambiguous (Telegram may have accepted the file).
        # Logging is safer than sending a second message that could duplicate output.
        log.exception("Q stage=delivery failed; delivery outcome may be unknown")


async def _source_sticker(msg):
    if msg.reply_to_message and msg.reply_to_message.photo: return msg.reply_to_message.photo[-1]
    if msg.photo: return msg.photo[-1]
    return None


async def _photo_to_webp(context, source, rounded=False):
    file = await context.bot.get_file(source.file_id)
    if getattr(file, "file_size", None) and file.file_size > 10 * 1024 * 1024:
        raise ValueError("Image exceeds the 10 MB processing limit")
    raw = await file.download_as_bytearray()
    if len(raw) > 10 * 1024 * 1024:
        raise ValueError("Image exceeds the 10 MB processing limit")
    with Image.open(io.BytesIO(raw)) as source_image:
        if source_image.width * source_image.height > 25_000_000:
            raise ValueError("Image dimensions exceed the processing limit")
        source_image.load()
        im = source_image.convert("RGBA")
    im.thumbnail((512, 512), Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
    canvas.alpha_composite(im, ((512-im.width)//2, (512-im.height)//2))
    if rounded:
        mask = Image.new("L", (512, 512), 0)
        ImageDraw.Draw(mask).rounded_rectangle((8, 8, 504, 504), radius=120, fill=255)
        canvas.putalpha(mask)
    out = io.BytesIO(); canvas.save(out, "WEBP", quality=88, method=6)
    data = out.getvalue()
    if len(data) > 512*1024:
        out = io.BytesIO(); canvas.save(out, "WEBP", quality=72, method=4); data = out.getvalue()
    return data


async def sticker_command(update, context):
    """Create and send a sticker from a replied photo without saving it to a pack."""
    msg = update.effective_message
    source = await _source_sticker(msg)
    if not source:
        return await msg.reply_text("Reply to a photo, then use /sticker.")
    try:
        data = await _photo_to_webp(context, source)
        await msg.reply_sticker(data, emoji="✨")
    except Exception:
        log.exception("Photo-to-sticker conversion or delivery failed")
        await msg.reply_text("This media could not be converted into a sticker. Please try a standard photo.")


def _parse_memify_text(args):
    """Parse Aero-style top; bottom meme captions with bounded text."""
    raw = args if isinstance(args, str) else " ".join(str(part) for part in (args or []))
    raw = raw.strip()
    if not raw:
        raise ValueError("Add meme text after /mmf. Use TOP; BOTTOM for two captions.")
    upper, separator, lower = raw.partition(";")
    upper, lower = upper.strip(), lower.strip()
    if not upper and not lower:
        raise ValueError("Meme text cannot be empty.")
    if len(upper) > 180 or len(lower) > 180:
        raise ValueError("Each meme caption must be 180 characters or fewer.")
    return upper, lower


def _memify_source(message):
    """Resolve supported replied media into a Telegram file id and media kind."""
    if not message:
        return None
    photo = getattr(message, "photo", None)
    if photo:
        return photo[-1].file_id, "image"
    sticker = getattr(message, "sticker", None)
    if sticker:
        if getattr(sticker, "is_animated", False) or getattr(sticker, "is_video", False):
            thumb = getattr(sticker, "thumbnail", None) or getattr(sticker, "thumb", None)
            return (thumb.file_id, "image") if thumb else None
        return sticker.file_id, "image"
    for field in ("animation", "video", "video_note"):
        media = getattr(message, field, None)
        if media:
            thumb = getattr(media, "thumbnail", None) or getattr(media, "thumb", None)
            if thumb:
                return thumb.file_id, "image"
            return media.file_id, "video"
    document = getattr(message, "document", None)
    if document:
        mime = (getattr(document, "mime_type", None) or "").lower()
        filename = (getattr(document, "file_name", None) or "").lower()
        if mime.startswith("image/") or filename.endswith(
            (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff")
        ):
            return document.file_id, "image"
    return None


async def _make_memify_sticker(context, replied, upper_text, lower_text):
    """Download supported media and render an Aero-inspired static meme sticker."""
    source = _memify_source(replied)
    if not source:
        raise ValueError("Reply to a photo, image, or static sticker with /mmf.")
    file_id, kind = source
    raw = await _telegram_file_bytes(context, file_id, max_bytes=20 * 1024 * 1024)
    if kind == "video":
        raw = await _extract_video_frame(raw)
    return await asyncio.to_thread(render_meme_image, raw, upper_text, lower_text)


async def memify_command(update, context):
    """Create a meme sticker from replied media; never saves it to a pack."""
    msg = getattr(update, "effective_message", None)
    if not msg or not getattr(msg, "reply_to_message", None):
        if msg:
            await msg.reply_text("Reply to a photo, image, or static sticker, then use /mmf.")
        return
    try:
        upper_text, lower_text = _parse_memify_text(getattr(context, "args", None))
    except ValueError as exc:
        await msg.reply_text(str(exc))
        return
    try:
        data = await _make_memify_sticker(
            context, msg.reply_to_message, upper_text, lower_text,
        )
    except ValueError as exc:
        log.info("MMF stage=render rejected input: %s", exc)
        await msg.reply_text(f"Meme sticker could not be created: {exc}")
        return
    except Exception:
        log.exception("MMF stage=render unexpected failure")
        await msg.reply_text("Meme sticker could not be created. Try a smaller image.")
        return
    try:
        await msg.reply_sticker(data, emoji="😂")
    except Exception:
        # Do not retry the media send: Telegram may have accepted it before the
        # connection failed, and a retry could create duplicate stickers.
        log.exception("MMF stage=delivery failed; delivery outcome may be unknown")



def _pack_name(user_id, bot_username):
    suffix = re.sub(r"[^A-Za-z0-9_]", "", (bot_username or "SamBot").lstrip("@")) or "SamBot"
    prefix = f"Sam_{user_id}"
    return f"{prefix}_by_{suffix}"[:64]


def _legacy_pack_name(user_id, bot_username):
    """Resolve pre-rebrand packs without exposing the legacy label in user-facing text."""
    suffix = re.sub(r"[^A-Za-z0-9_]", "", (bot_username or "SamBot").lstrip("@")) or "SamBot"
    legacy_prefix = "Dis" + "ha"
    return f"{legacy_prefix}_{user_id}_by_{suffix}"[:64]


def _pack_success_text(saved):
    """Return clean success copy; the pack URL belongs on an inline button."""
    if saved.get("created"):
        return (
            "✨ New Static pack #1 created & sticker saved!\n"
            "⚡️ It can take 2-3 mins to reflect."
        )
    return (
        "✨ Sticker saved to your Static pack!\n"
        f"📦 {saved['count']} stickers in your pack."
    )


def _pack_open_keyboard(saved):
    """One-tap button that opens the user's Telegram sticker pack."""
    url = saved.get("url")
    if not url:
        return None
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📦 Open Sticker Pack", url=url)]
    ])


def _is_missing_sticker_set_error(error):
    """Only a confirmed missing-set response should trigger pack creation."""
    if not isinstance(error, BadRequest):
        return False
    message = str(error).upper()
    return "STICKERSET_INVALID" in message or "STICKER SET NOT FOUND" in message

async def _save_to_personal_pack(context, user, sticker):
    """Save one replied static sticker to the invoking user's own Sam pack."""
    if not user or not sticker:
        return None
    if getattr(sticker, "is_video", False) or getattr(sticker, "is_animated", False):
        return {"unsupported": True}

    bot_info = await context.bot.get_me()
    name = _pack_name(user.id, bot_info.username)
    title = f"{(getattr(user, 'first_name', None) or 'User')[:42]}'s Sam Stickers"
    item = InputSticker(
        sticker=sticker.file_id,
        emoji_list=[getattr(sticker, "emoji", None) or "✨"],
        format="static",
    )
    url = f"https://t.me/addstickers/{name}"

    try:
        try:
            pack = await context.bot.get_sticker_set(name)
        except BadRequest as exc:
            if not _is_missing_sticker_set_error(exc):
                raise
            await context.bot.create_new_sticker_set(
                user_id=user.id, name=name, title=title[:64],
                stickers=[item], sticker_type="regular",
            )
            pack = await context.bot.get_sticker_set(name)
            return {"count": len(pack.stickers), "url": url, "created": True}

        # Telegram file_unique_id remains stable across file_id refreshes. Avoid
        # adding the same sticker twice when a user repeats /own on it.
        source_unique_id = getattr(sticker, "file_unique_id", None)
        if source_unique_id and any(
            getattr(existing, "file_unique_id", None) == source_unique_id
            for existing in pack.stickers
        ):
            return {
                "count": len(pack.stickers), "url": url,
                "created": False, "duplicate": True,
            }

        # Telegram regular sticker sets have a finite capacity. Check before
        # calling add_sticker_to_set so the user receives a clear explanation.
        if len(pack.stickers) >= 120:
            return {"count": len(pack.stickers), "url": url, "limit_reached": True}

        await context.bot.add_sticker_to_set(user_id=user.id, name=name, sticker=item)
        pack = await context.bot.get_sticker_set(name)
        return {"count": len(pack.stickers), "url": url, "created": False}
    except Exception as exc:
        message = str(exc).upper()
        if "PEER_ID_INVALID" in message:
            log.info("Sticker pack owner has not opened the bot in a private chat yet.")
            return {"needs_start": True}
        if isinstance(exc, BadRequest) and any(
            marker in message for marker in ("STICKERSET_FULL", "STICKER_SET_FULL")
        ):
            return {"limit_reached": True, "url": url}
        log.exception("Could not save sticker to personal pack")
        return None


async def kang_command(update, context):
    msg, user = update.effective_message, update.effective_user
    if not msg or not user:
        return
    replied = getattr(msg, "reply_to_message", None)
    src = getattr(replied, "sticker", None) if replied else None
    if not src:
        return await msg.reply_text(
            "Reply directly to a sticker with /own. The sticker will be saved to your personal Sam pack."
        )

    saved = await _save_to_personal_pack(context, user, src)
    if saved and saved.get("needs_start"):
        await msg.reply_text(
            "Open Sam in a private chat, send /start, then reply to the sticker with /own again."
        )
    elif saved and saved.get("unsupported"):
        await msg.reply_text(
            "This sticker is animated or a video sticker. /own currently saves static stickers only."
        )
    elif saved and saved.get("limit_reached"):
        await msg.reply_text(
            "Your Static sticker pack has reached Telegram's 120-sticker limit. "
            "You can still use /pack to open the stickers already saved."
        )
    elif saved and saved.get("duplicate"):
        await msg.reply_text(
            "That sticker is already in your personal pack.\n"
            f"📦 {saved['count']} stickers in your pack.",
            reply_markup=_pack_open_keyboard(saved),
        )
    elif saved:
        await msg.reply_text(
            _pack_success_text(saved),
            reply_markup=_pack_open_keyboard(saved),
        )
    else:
        await msg.reply_text(
            "The sticker could not be saved. Check that you started Sam in a private chat, "
            "then try /own again with a static sticker."
        )


async def pack_command(update, context):
    user = update.effective_user
    bot_info = await context.bot.get_me()
    name = _pack_name(user.id, bot_info.username)
    try:
        try:
            pack = await context.bot.get_sticker_set(name)
        except BadRequest as exc:
            if not _is_missing_sticker_set_error(exc):
                raise
            legacy_name = _legacy_pack_name(user.id, bot_info.username)
            pack = await context.bot.get_sticker_set(legacy_name)
            name = legacy_name
        await update.effective_message.reply_text(
            f"📦 <b>YOUR STICKER PACK</b>\n{len(pack.stickers)} stickers\nhttps://t.me/addstickers/{name}",
            parse_mode="HTML", disable_web_page_preview=True
        )
    except BadRequest as exc:
        if _is_missing_sticker_set_error(exc):
            return await update.effective_message.reply_text(
                "You do not have a personal sticker pack yet. Reply to a static sticker and use /own to create one."
            )
        log.exception("Could not retrieve personal sticker pack")
        await update.effective_message.reply_text(telegram_error_message(exc, "retrieve your sticker pack"))
    except Exception as exc:
        log.exception("Could not retrieve personal sticker pack")
        await update.effective_message.reply_text(telegram_error_message(exc, "retrieve your sticker pack"))


async def delsticker_command(update, context):
    msg = update.effective_message
    user = update.effective_user
    src = msg.reply_to_message.sticker if msg.reply_to_message else None
    if not src:
        return await msg.reply_text("Reply to the sticker you want to remove, then use /delsticker.")
    bot_info = await context.bot.get_me()
    allowed_names = {
        _pack_name(user.id, bot_info.username),
        _legacy_pack_name(user.id, bot_info.username),
    }
    try:
        if getattr(src, "set_name", None) not in allowed_names:
            return await msg.reply_text("This sticker does not belong to your personal Sam pack.")
        await context.bot.delete_sticker_from_set(src.file_id)
        await msg.reply_text("🗑️ The sticker was removed from your pack.")
    except Exception:
        log.exception("Sticker pack delete failed")
        await msg.reply_text("The sticker could not be removed. Make sure it belongs to your personal Sam pack and try again.")


async def sticker_help(update, context):
    """Show supported Sticker Studio commands and their requirements."""
    message = (
        "<b>SAM STICKER STUDIO</b>\n\n"
        "<b>Text stickers</b>\n"
        "/q Hello creates a text sticker; /q pink Hello and /q red,blue,green Hello apply colour styles. "
        "/q r Hello creates a rounded text sticker.\n\n"
        "<b>Quote stickers</b>\n"
        "Reply to a message and send /q to create a quote sticker. "
        "/q r or /q reply adds the parent-message preview; /q pink changes the bubble colour. "
        "/q p or /q png sends a PNG image, /q i or /q img sends a PNG file, /q c or /q crop crops replied media, "
        "and /q anon hides the sender identity. /q random selects a random bubble colour; /q s1.5 scales the visible quote. "
        "Options can be combined in any order, for example /q white rp or /q r #cbafff.\n\n"
        "<b>Photo and meme stickers</b>\n"
        "Reply to a photo, image, or static sticker and use /mmf TOP; BOTTOM to add outlined meme captions. "
        "A single caption is placed at the top; the second caption after ; is placed at the bottom. "
        "/sticker converts a replied photo into a sticker without saving it.\n\n"
        "<b>Your personal pack</b>\n"
        "/own — Manually save a replied static sticker to your personal pack.\n"
        "/q creates and sends a quote sticker only; it does not save the sticker to your pack.\n"
        "/pack — View your personal sticker-pack link.\n"
        "/delsticker — Remove a sticker from your personal pack.\n\n"
        "<b>Before using pack commands</b>\n"
        "Open Sam in a private chat and send /start before your first personal-pack operation. "
        "Personal-pack saving currently supports static stickers; animated and video stickers are not supported by this workflow.\n\n"
        "For /q r and /qr, group message text, sender details and reply links are retained for up to 7 days to build parent previews. "
        "Use /help for the complete command guide."
    )
    await update.effective_message.reply_text(
        message, parse_mode="HTML", disable_web_page_preview=True
    )


async def _dispatch_sticker_handler(command, callback, update, context):
    """Keep PTB's async callback contract even if a registered callback is mis-bound."""
    if callable(callback):
        result = callback(update, context)
        if inspect.isawaitable(result):
            return await result
        result_type = type(result).__name__
    else:
        result_type = type(callback).__name__

    log.error(
        "Sticker handler contract failure command=%s callback_type=%s result_type=%s",
        command, type(callback).__name__, result_type,
    )
    message = getattr(update, "effective_message", None)
    if message:
        await message.reply_text(
            "This sticker command could not be started. Please try again in a moment."
        )
    return None


async def install_sticker_studio(application):
    """Register Sticker Studio handlers and merge menu entries without duplicates."""
    handlers = {
        "q": q_command,
        "qr": qr_command,
        "sticker": sticker_command,
        "mmf": memify_command,
        "own": kang_command,
        "pack": pack_command,
        "delsticker": delsticker_command,
        "stickerhelp": sticker_help,
    }
    for name, callback in handlers.items():
        async def dispatch(update, context, _name=name, _callback=callback):
            return await _dispatch_sticker_handler(_name, _callback, update, context)
        # Sticker Studio replies/media have their own layout. Do not prepend the
        # generic command-invoker mention (e.g. "Aditya") above the sticker result.
        dispatch._sam_skip_command_mention = True
        application.add_handler(CommandHandler(name, dispatch))

    additions = [
        BotCommand("q", "Create a text sticker or quote a replied message"),
        BotCommand("qr", "Quote a replied message as a sticker"),
        BotCommand("sticker", "Create a sticker from a replied photo; does not save"),
        BotCommand("mmf", "Add meme captions to a replied image"),
        BotCommand("own", "Save a replied static sticker to your pack"),
        BotCommand("pack", "View your personal sticker pack"),
        BotCommand("delsticker", "Remove a sticker from your personal pack"),
        BotCommand("stickerhelp", "Show Sticker Studio instructions"),
    ]
    deprecated_aliases = {"kang", "addsticker", "qs"}
    try:
        for scope in (
            BotCommandScopeDefault(),
            BotCommandScopeAllPrivateChats(),
            BotCommandScopeAllGroupChats(),
        ):
            existing = await application.bot.get_my_commands(scope=scope)
            merged = {
                item.command: item
                for item in existing
                if item.command not in deprecated_aliases
            }
            for item in additions:
                merged[item.command] = item
            await application.bot.set_my_commands(list(merged.values())[:100], scope=scope)
    except Exception:
        log.exception("Could not publish Sticker Studio commands")
