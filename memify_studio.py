"""Aero-inspired meme sticker rendering for SAM.

Creates static, Telegram-ready WEBP stickers locally. No external quote API.
"""
import asyncio
import io
import logging
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps
from telegram import Update
from telegram.ext import ContextTypes

log = logging.getLogger("sam.stickers.memify")
MAX_DOWNLOAD_BYTES = 20 * 1024 * 1024
MAX_PIXELS = 25_000_000
MAX_TEXT_CHARS = 500
CANVAS_SIZE = 512
FONT_PATH = Path(__file__).resolve().parent / "assets" / "fonts" / "NotoSans-Regular.ttf"


def _font(size):
    for path in (FONT_PATH, Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")):
        try:
            return ImageFont.truetype(str(path), size)
        except (OSError, ValueError):
            continue
    return ImageFont.load_default()


def _wrap_pixels(draw, text, font, max_width):
    """Wrap by measured pixel width, preserving words and explicit newlines."""
    lines = []
    for paragraph in (text or "").splitlines() or [""]:
        current = ""
        for word in paragraph.split():
            candidate = f"{current} {word}".strip()
            if current and draw.textbbox((0, 0), candidate, font=font)[2] > max_width:
                lines.append(current)
                current = word
            else:
                current = candidate
            if draw.textbbox((0, 0), current, font=font)[2] > max_width:
                # Only split a word when that single word is wider than the canvas.
                chunk = ""
                pieces = []
                for char in current:
                    trial = chunk + char
                    if chunk and draw.textbbox((0, 0), trial, font=font)[2] > max_width:
                        pieces.append(chunk)
                        chunk = char
                    else:
                        chunk = trial
                current = chunk
                lines.extend(pieces)
        if current:
            lines.append(current)
    return lines or [""]


def _fit_caption(draw, text, max_width, max_height, preferred=54):
    """Choose a font size and lines that fit the available caption band."""
    text = (text or "").strip()[:MAX_TEXT_CHARS]
    for size in range(preferred, 23, -2):
        font = _font(size)
        lines = _wrap_pixels(draw, text, font, max_width)
        if len(lines) > 4:
            continue
        heights = [max(1, draw.textbbox((0, 0), line or " ", font=font)[3] -
                       draw.textbbox((0, 0), line or " ", font=font)[1]) for line in lines]
        if sum(heights) + max(0, len(lines) - 1) * 8 <= max_height:
            return font, lines, heights
    font = _font(23)
    lines = _wrap_pixels(draw, text, font, max_width)[:4]
    heights = [max(1, draw.textbbox((0, 0), line or " ", font=font)[3] -
                   draw.textbbox((0, 0), line or " ", font=font)[1]) for line in lines]
    return font, lines, heights


def render_memify_sticker(raw: bytes, caption: str) -> bytes:
    """Render top[;bottom] meme text over a square transparent WEBP canvas."""
    if not raw:
        raise ValueError("The replied image is empty.")
    if not caption or not caption.strip():
        raise ValueError("Add meme text after /mmf.")
    if len(caption) > MAX_TEXT_CHARS:
        raise ValueError(f"Meme text must be {MAX_TEXT_CHARS} characters or fewer.")

    top_text, separator, bottom_text = caption.partition(";")
    top_text, bottom_text = top_text.strip(), bottom_text.strip()
    if not top_text and not bottom_text:
        raise ValueError("Add text before or after the semicolon.")

    try:
        with Image.open(io.BytesIO(raw)) as source:
            if source.width * source.height > MAX_PIXELS:
                raise ValueError("Image dimensions exceed the processing limit.")
            source.seek(0)
            source.load()
            image = ImageOps.exif_transpose(source).convert("RGBA")
    except (OSError, ValueError) as exc:
        if isinstance(exc, ValueError) and "processing limit" in str(exc):
            raise
        raise ValueError("The replied media is not a supported image.") from exc

    image.thumbnail((CANVAS_SIZE, CANVAS_SIZE), Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (CANVAS_SIZE, CANVAS_SIZE), (0, 0, 0, 0))
    canvas.alpha_composite(image, ((CANVAS_SIZE - image.width) // 2,
                                   (CANVAS_SIZE - image.height) // 2))
    draw = ImageDraw.Draw(canvas)
    max_width = 468
    bands = []
    if top_text:
        bands.append((top_text, 14, 132, "top"))
    if bottom_text:
        bands.append((bottom_text, 366, 132, "bottom"))

    for text, band_y, band_h, position in bands:
        font, lines, heights = _fit_caption(draw, text, max_width, band_h - 12)
        total_h = sum(heights) + max(0, len(lines) - 1) * 8
        y = band_y + max(0, (band_h - total_h) // 2)
        for line, height in zip(lines, heights):
            box = draw.textbbox((0, 0), line, font=font, stroke_width=3)
            width = box[2] - box[0]
            x = (CANVAS_SIZE - width) / 2
            draw.text((x, y), line, font=font, fill=(255, 255, 255, 255),
                      stroke_width=4, stroke_fill=(0, 0, 0, 255))
            y += height + 8

    output = io.BytesIO()
    canvas.save(output, format="WEBP", quality=88, method=6)
    data = output.getvalue()
    if len(data) > 512 * 1024:
        output = io.BytesIO()
        canvas.save(output, format="WEBP", quality=72, method=4)
        data = output.getvalue()
    if len(data) > 512 * 1024:
        raise ValueError("The generated sticker exceeds Telegram's 512 KB limit.")
    return data


async def memify_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Create a meme sticker from a replied photo or static sticker."""
    message = update.effective_message
    replied = getattr(message, "reply_to_message", None) if message else None
    if not replied:
        return await message.reply_text("Reply to a photo or static sticker, then use /mmf TOP TEXT; BOTTOM TEXT.")

    media = getattr(replied, "photo", None)
    sticker = getattr(replied, "sticker", None)
    document = getattr(replied, "document", None)
    if sticker and (getattr(sticker, "is_animated", False) or getattr(sticker, "is_video", False)):
        return await message.reply_text("Animated and video stickers are not supported by /mmf yet.")
    if media:
        file_id = media[-1].file_id
    elif sticker:
        file_id = sticker.file_id
    elif document and (getattr(document, "mime_type", "") or "").lower().startswith("image/"):
        file_id = document.file_id
    else:
        return await message.reply_text("Reply to a photo, image file, or static sticker.")

    caption = " ".join(getattr(context, "args", []) or []).strip()
    if not caption:
        return await message.reply_text(
            "Usage: /mmf TOP TEXT; BOTTOM TEXT\n"
            "Example: /mmf WHEN IT WORKS; FIRST TRY"
        )
    status = await message.reply_text("🎨 Creating your meme sticker…")
    try:
        tg_file = await asyncio.wait_for(context.bot.get_file(file_id), timeout=15)
        size = getattr(tg_file, "file_size", None)
        if size and size > MAX_DOWNLOAD_BYTES:
            raise ValueError("The replied image exceeds the 20 MB processing limit.")
        payload = await asyncio.wait_for(tg_file.download_as_bytearray(), timeout=20)
        raw = bytes(payload)
        if not raw or len(raw) > MAX_DOWNLOAD_BYTES:
            raise ValueError("The replied image is empty or exceeds the 20 MB processing limit.")
        data = await asyncio.to_thread(render_memify_sticker, raw, caption)
        await message.reply_sticker(data, emoji="😂")
    except ValueError as exc:
        await status.edit_text(str(exc))
        return
    except (asyncio.TimeoutError, Exception):
        log.exception("Meme sticker generation failed")
        await status.edit_text("Meme sticker could not be created. Try another image or shorter text.")
        return
    try:
        await status.delete()
    except Exception:
        pass
