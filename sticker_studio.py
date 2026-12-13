"""Disha Sticker Studio: quick text stickers, photo conversion and personal packs."""
import io
import re
import logging
from PIL import Image, ImageDraw, ImageFont, ImageOps
from telegram import BotCommand, BotCommandScopeDefault, BotCommandScopeAllPrivateChats, BotCommandScopeAllGroupChats, InputSticker
from telegram.ext import CommandHandler

log = logging.getLogger("disha.stickers")

COLORS = {
    "red": (231, 76, 60), "blue": (52, 120, 246), "green": (46, 180, 110),
    "pink": (239, 105, 170), "purple": (142, 91, 210), "black": (24, 27, 35),
    "white": (245, 247, 250), "yellow": (255, 205, 65), "orange": (245, 145, 55),
    "cyan": (60, 190, 210), "grey": (110, 120, 135), "gray": (110, 120, 135),
}
DEFAULT_COLORS = [(94, 82, 220), (236, 92, 150)]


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
    return lines[:8]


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
        draw.text((x, y), line, font=font, fill="white", stroke_width=4, stroke_fill=(20, 20, 30, 190))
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



def render_quote_sticker(text, sender_name, avatar_bytes=None):
    """Create a rounded quote card showing the replied user's identity and message."""
    text = (text or "").strip()
    if not text:
        text = "Shared a media message"
    text = text[:600]
    sender_name = (sender_name or "Telegram User").strip()[:48]

    size = 512
    outer = _gradient((size, size), DEFAULT_COLORS).convert("RGBA")
    outer_mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(outer_mask).rounded_rectangle((7, 7, 505, 505), radius=76, fill=255)
    outer.putalpha(outer_mask)

    card = Image.new("RGBA", (472, 472), (25, 28, 43, 255))
    d = ImageDraw.Draw(card)
    d.rounded_rectangle((0, 0, 471, 471), radius=58, fill=(25, 28, 43, 248))
    d.rounded_rectangle((22, 24, 30, 448), radius=4, fill=(239, 105, 170, 255))

    avatar_size = 88
    avatar = None
    if avatar_bytes:
        try:
            avatar = Image.open(io.BytesIO(avatar_bytes)).convert("RGBA")
            avatar = ImageOps.fit(avatar, (avatar_size, avatar_size), method=Image.Resampling.LANCZOS)
        except Exception:
            log.exception("Quote avatar decode failed")
    if avatar is None:
        avatar = Image.new("RGBA", (avatar_size, avatar_size), (105, 87, 220, 255))
        ad = ImageDraw.Draw(avatar)
        initial = (sender_name[:1] or "?").upper()
        af = _font(48)
        bb = ad.textbbox((0, 0), initial, font=af)
        ad.text(((avatar_size - (bb[2] - bb[0])) / 2 - bb[0],
                 (avatar_size - (bb[3] - bb[1])) / 2 - bb[1]),
                initial, font=af, fill=(255, 255, 255, 255))
    avatar_mask = Image.new("L", (avatar_size, avatar_size), 0)
    ImageDraw.Draw(avatar_mask).ellipse((0, 0, avatar_size - 1, avatar_size - 1), fill=255)
    avatar.putalpha(avatar_mask)
    card.alpha_composite(avatar, (50, 48))

    name_font = _font(29)
    name_x, name_y = 155, 62
    d.text((name_x, name_y), sender_name, font=name_font, fill=(255, 255, 255, 255))
    d.rounded_rectangle((155, 108, 420, 114), radius=3, fill=(239, 105, 170, 255))
    d.text((50, 151), "“", font=_font(66), fill=(239, 105, 170, 255))

    body = text.replace("\\r", "")
    paragraphs = body.splitlines() or [body]
    font_size = 35
    while font_size >= 22:
        body_font = _font(font_size)
        lines = []
        for paragraph in paragraphs:
            lines.extend(_wrap(d, paragraph, body_font, 365) or [""])
        if len(lines) <= 8:
            heights = [d.textbbox((0, 0), line or " ", font=body_font)[3] -
                       d.textbbox((0, 0), line or " ", font=body_font)[1] for line in lines]
            total_h = sum(heights) + max(0, len(heights) - 1) * 12
            if total_h <= 252:
                break
        font_size -= 2

    if len(lines) > 8:
        lines = lines[:8]
        if lines:
            lines[-1] = lines[-1][:max(1, len(lines[-1]) - 1)] + "…"
    heights = [d.textbbox((0, 0), line or " ", font=body_font)[3] -
               d.textbbox((0, 0), line or " ", font=body_font)[1] for line in lines]
    total_h = sum(heights) + max(0, len(heights) - 1) * 12
    y = max(176, 220 + (235 - total_h) / 2)
    for line, line_h in zip(lines, heights):
        d.text((54, y), line, font=body_font, fill=(248, 248, 252, 255))
        y += line_h + 12

    outer.alpha_composite(card, (20, 20))
    output = io.BytesIO()
    outer.save(output, "WEBP", quality=90, method=6)
    return output.getvalue()


async def _make_quote_sticker(context, replied):
    sender = replied.from_user
    sender_name = getattr(sender, "full_name", None) if sender else None
    if not sender_name and replied.sender_chat:
        sender_name = replied.sender_chat.title
    sender_name = sender_name or "Telegram User"

    quote_text = replied.text or replied.caption or ""
    if not quote_text:
        if replied.sticker:
            quote_text = "Sent a sticker"
        elif replied.photo:
            quote_text = replied.caption or "Shared a photo"
        elif replied.video or replied.animation:
            quote_text = replied.caption or "Shared a video"
        elif replied.voice or replied.audio:
            quote_text = "Shared a voice message"
        else:
            quote_text = "Shared a message"

    avatar_bytes = None
    if sender:
        try:
            photos = await context.bot.get_user_profile_photos(user_id=sender.id, limit=1)
            if photos.total_count and photos.photos:
                avatar_file = await context.bot.get_file(photos.photos[0][-1].file_id)
                avatar_bytes = bytes(await avatar_file.download_as_bytearray())
        except Exception:
            log.info("Could not retrieve quote profile photo; using initials fallback", exc_info=True)
    return render_quote_sticker(quote_text, sender_name, avatar_bytes)

async def q_command(update, context):
    msg, user = update.effective_message, update.effective_user
    if not msg or not user:
        return

    replied = msg.reply_to_message
    args = context.args or []

    # /q r is Baka-style quote mode: render the replied sender's avatar, name and message.
    if args and args[0].lower() == "r":
        if not replied:
            return await msg.reply_text(
                "💬 <b>QUOTE STICKER</b>\\n"
                "Jis user ka quote sticker banana hai, uske message par reply karke <code>/q r</code> bhejo.\\n"
                "Uska profile photo, name aur message ek rounded sticker mein aayega.",
                parse_mode="HTML",
            )
        try:
            data = await _make_quote_sticker(context, replied)
            sent = await msg.reply_sticker(data, emoji="💬")
            saved = await _save_to_personal_pack(context, user, sent.sticker)
            if saved:
                await msg.reply_text(
                    f"✅ Quote sticker saved to your Static pack #{saved['count']}\\n{saved['url']}",
                    disable_web_page_preview=True,
                )
            else:
                await msg.reply_text(
                    "Quote sticker ban gaya! Auto-save nahi ho paaya. Sticker par reply karke /own bhejo."
                )
        except Exception:
            log.exception("Quote sticker generation failed")
            await msg.reply_text("Quote sticker nahi ban paaya. Kisi user ke normal text message par reply karke try karo.")
        return

    colors, rounded, text = _color_args(args)
    if replied and replied.photo and not text:
        try:
            data = await _photo_to_webp(context, replied.photo[-1], rounded)
            sent = await msg.reply_sticker(data, emoji="✨")
            saved = await _save_to_personal_pack(context, user, sent.sticker)
            if saved:
                await msg.reply_text(
                    f"✅ Sticker saved to your Static pack #{saved['count']}\\n{saved['url']}",
                    disable_web_page_preview=True,
                )
            else:
                await msg.reply_text("Sticker ban gaya! Auto-save fail hua. Is sticker par reply karke /own bhejo.")
        except Exception:
            log.exception("Reply-photo quick sticker failed")
            await msg.reply_text("Photo sticker nahi ban paaya. Ek normal photo try karo.")
        return

    if not text and replied:
        text = replied.text or replied.caption or ""
    if not text:
        return await msg.reply_text(
            "🎨 <b>DISHA QUICK STICKERS</b>\\n"
            "<code>/q Hello</code> — gradient text sticker\\n"
            "<code>/q r</code> — replied user ka avatar + name + message quote sticker\\n"
            "<code>/q red Hello</code> — colour style\\n"
            "Photo par <code>/q</code> reply — photo sticker\\n"
            "Generated stickers automatically save to your Static pack.",
            parse_mode="HTML",
        )
    try:
        data = render_text_sticker(text, colors, rounded)
        sent = await msg.reply_sticker(data, emoji="✨")
        saved = await _save_to_personal_pack(context, user, sent.sticker)
        if saved:
            await msg.reply_text(
                f"✅ Sticker saved to your Static pack #{saved['count']}\\n{saved['url']}",
                disable_web_page_preview=True,
            )
        else:
            await msg.reply_text("Sticker ban gaya! Auto-save fail hua. Is sticker par reply karke /own bhejo.")
    except Exception:
        log.exception("Quick sticker generation failed")
        await msg.reply_text("Sticker create nahi ho paaya. Thoda chhota text try karo.")

