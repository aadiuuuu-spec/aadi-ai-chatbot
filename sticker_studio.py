"""Disha Sticker Studio: quick text stickers, photo conversion and personal packs."""
import io
import re
import logging
from PIL import Image, ImageDraw, ImageFont, ImageOps
from telegram import InputSticker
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
    candidates = (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        "DejaVuSans-Bold.ttf",
        "NotoSansCJK-Regular.ttc",
    )
    for name in candidates:
        try:
            return ImageFont.truetype(name, size)
        except (OSError, ValueError):
            continue
    # Pillow's scalable default avoids silently dropping to a tiny bitmap font.
    try:
        return ImageFont.load_default(size=size)
    except TypeError as exc:
        raise RuntimeError("No scalable Unicode font is available for sticker rendering") from exc


def _wrap(draw, text, font, max_width):
    """Wrap text by measured glyph width; also supports scripts without spaces."""
    lines, current = [], ""
    for paragraph in (text or "").splitlines() or [""]:
        if not paragraph:
            lines.append("")
            continue
        tokens = re.findall(r"\\S+\\s*|\\s+", paragraph)
        for token in tokens:
            candidate = current + token
            if not current or draw.textbbox((0, 0), candidate.rstrip(), font=font)[2] <= max_width:
                current = candidate
                continue
            if current.strip():
                lines.append(current.strip())
            current = ""
            # Split an overlong token (CJK and long URLs included) by glyph.
            for char in token:
                candidate = current + char
                if current and draw.textbbox((0, 0), candidate, font=font)[2] > max_width:
                    lines.append(current.rstrip())
                    current = char
                else:
                    current = candidate
        if current.strip():
            lines.append(current.strip())
            current = ""
    return lines or [""]


def _clean_quote_text(value):
    value = (value or "").replace("\\r", "").replace("\\x00", "")
    value = re.sub(r"(?<!\\w)#[\\w\\u00c0-\\u024f]+", "", value)
    value = re.sub(r"(?m)^\\s*[.。·…]{1,}\\s*$", "", value)
    value = re.sub(r"[ \\t]+", " ", value)
    value = re.sub(r"\\n[ \\t]*\\n(?:[ \\t]*\\n)+", "\\n\\n", value)
    return value.strip(" \\n\\t")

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


def render_text_sticker(text, colors=None, rounded=False, sender_name="Telegram User", avatar_bytes=None):
    """Render a text sticker using the same dark quote-card design."""
    return render_quote_sticker(
        text=text,
        sender_name=sender_name,
        avatar_bytes=avatar_bytes,
    )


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



def render_quote_sticker(text, sender_name, avatar_bytes=None, photo_bytes=None, reply_preview=None):
    """Render a 512x512 dark quote card with optional photo and replied-message preview."""
    size = 512
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    card_box = (12, 12, 500, 500)
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle(card_box, radius=42, fill=(25, 28, 36, 255))

    sender_name = _clean_quote_text(sender_name or "Telegram User")[:48] or "Telegram User"
    body = _clean_quote_text(text)[:3000]
    preview = _clean_quote_text(reply_preview or "")[:240]

    avatar_size = 70
    avatar = None
    if avatar_bytes:
        try:
            avatar = Image.open(io.BytesIO(avatar_bytes)).convert("RGBA")
            avatar = ImageOps.fit(avatar, (avatar_size, avatar_size), method=Image.Resampling.LANCZOS)
        except Exception:
            log.exception("Quote avatar decode failed")
    if avatar is None:
        avatar = Image.new("RGBA", (avatar_size, avatar_size), (77, 91, 118, 255))
        ad = ImageDraw.Draw(avatar)
        initial = sender_name[:1].upper()
        af = _font(36)
        bb = ad.textbbox((0, 0), initial, font=af)
        ad.text(((avatar_size - (bb[2] - bb[0])) / 2 - bb[0],
                 (avatar_size - (bb[3] - bb[1])) / 2 - bb[1]),
                initial, font=af, fill=(255, 255, 255, 255))
    mask = Image.new("L", (avatar_size, avatar_size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, avatar_size - 1, avatar_size - 1), fill=255)
    avatar.putalpha(mask)
    canvas.alpha_composite(avatar, (38, 34))

    draw = ImageDraw.Draw(canvas)
    name_font = _font(27)
    while draw.textbbox((0, 0), sender_name, font=name_font)[2] > 390:
        if getattr(name_font, "size", 28) <= 20:
            break
        name_font = _font(max(20, name_font.size - 2))
    draw.text((126, 53), sender_name, font=name_font, fill=(246, 247, 250, 255))
    draw.text((126, 88), "Telegram message", font=_font(17), fill=(151, 160, 175, 255))

    y = 122
    if preview:
        preview_box = (36, y, 476, y + 58)
        draw.rounded_rectangle(preview_box, radius=14, fill=(43, 48, 60, 255))
        draw.rounded_rectangle((36, y, 41, y + 58), radius=2, fill=(129, 145, 170, 255))
        preview_font = _font(19)
        preview_lines = _wrap(draw, preview, preview_font, 410)[:2]
        for i, line in enumerate(preview_lines):
            draw.text((54, y + 9 + i * 22), line, font=preview_font, fill=(190, 198, 211, 255))
        y += 70

    if photo_bytes:
        try:
            with Image.open(io.BytesIO(photo_bytes)) as source:
                source.load()
                photo = ImageOps.contain(source.convert("RGB"), (420, 178), method=Image.Resampling.LANCZOS)
            photo_layer = Image.new("RGBA", (420, 178), (35, 39, 49, 255))
            photo_layer.alpha_composite(photo.convert("RGBA"), ((420-photo.width)//2, (178-photo.height)//2))
            photo_mask = Image.new("L", (420, 178), 0)
            ImageDraw.Draw(photo_mask).rounded_rectangle((0, 0, 419, 177), radius=18, fill=255)
            photo_layer.putalpha(photo_mask)
            canvas.alpha_composite(photo_layer, (46, y))
            y += 190
        except Exception as exc:
            raise ValueError("The replied photo could not be decoded") from exc

    body = body or ("Photo" if photo_bytes else "Shared a media message")
    body_top = y + 6
    bottom = 476
    available_h = max(34, bottom - body_top)
    max_lines = min(12, max(1, (available_h + 5) // 34))
    body_font_size = 34
    body_lines = []
    while body_font_size >= 28:
        body_font = _font(body_font_size)
        body_lines = _wrap(draw, body, body_font, 420)
        line_height = max(32, body_font_size + 7)
        if len(body_lines) <= max_lines and len(body_lines) * line_height <= available_h:
            break
        body_font_size -= 2
    body_font_size = max(28, body_font_size)
    body_font = _font(body_font_size)
    body_lines = _wrap(draw, body, body_font, 420)
    line_height = max(34, body_font_size + 7)
    max_visible = min(12, max(1, available_h // line_height))
    if len(body_lines) > max_visible:
        body_lines = body_lines[:max_visible]
        last = body_lines[-1].rstrip()
        while last and draw.textbbox((0, 0), last + "…", font=body_font)[2] > 420:
            last = last[:-1]
        body_lines[-1] = (last or body_lines[-1][:1]) + "…"

    for line in body_lines:
        if y + line_height > bottom:
            break
        draw.text((46, y + 4), line, font=body_font, fill=(246, 247, 250, 255))
        y += line_height

    output = io.BytesIO()
    canvas.save(output, "WEBP", quality=88, method=6)
    data = output.getvalue()
    if len(data) > 512 * 1024:
        output = io.BytesIO()
        canvas.save(output, "WEBP", quality=72, method=6)
        data = output.getvalue()
    if len(data) > 512 * 1024:
        raise ValueError("Rendered sticker exceeds Telegram's 512 KB static sticker limit")
    return data


async def _make_quote_sticker(context, replied, requester=None, plain_text=None):
    sender = replied.from_user if replied else requester
    sender_name = getattr(sender, "full_name", None) if sender else None
    if not sender_name and replied and replied.sender_chat:
        sender_name = replied.sender_chat.title
    sender_name = sender_name or "Telegram User"

    quote_text = plain_text if plain_text is not None else (replied.text or replied.caption or "")
    if replied and not quote_text and not replied.photo:
        if replied.sticker:
            quote_text = "Sent a sticker"
        elif replied.video or replied.animation:
            quote_text = "Shared a video"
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

    photo_bytes = None
    if replied and replied.photo:
        try:
            photo_file = await context.bot.get_file(replied.photo[-1].file_id)
            photo_bytes = bytes(await photo_file.download_as_bytearray())
        except Exception as exc:
            raise ValueError("Could not download the replied photo") from exc

    reply_preview = ""
    if replied and replied.reply_to_message:
        quoted = replied.reply_to_message
        reply_preview = quoted.text or quoted.caption or (
            "Photo" if quoted.photo else "Media message"
        )
        reply_sender = getattr(quoted.from_user, "full_name", None) if quoted.from_user else ""
        if reply_sender:
            reply_preview = f"{reply_sender}: {reply_preview}"

    return render_quote_sticker(
        quote_text, sender_name, avatar_bytes,
        photo_bytes=photo_bytes, reply_preview=reply_preview,
    )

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
            if saved and saved.get("needs_start"):
                await msg.reply_text("Sticker ban gaya! Pack save karne ke liye Disha PM mein /start bhejo, phir /own use karo.")
            elif saved and saved.get("limit_reached"):
                await msg.reply_text("Tumhara Static Pack Telegram ki 120-sticker limit tak pahunch gaya hai.")
            elif saved:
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
            if saved and saved.get("needs_start"):
                await msg.reply_text("Sticker ban gaya! Pack save karne ke liye Disha PM mein /start bhejo, phir /own use karo.")
            elif saved:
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
        if saved and saved.get("needs_start"):
            await msg.reply_text("Sticker ban gaya! Pack save karne ke liye Disha PM mein /start bhejo, phir /own use karo.")
        elif saved and saved.get("limit_reached"):
            await msg.reply_text("Tumhara Static Pack Telegram ki 120-sticker limit tak pahunch gaya hai.")
        elif saved:
            await msg.reply_text(
                f"✅ Sticker saved to your Static pack #{saved['count']}\\n{saved['url']}",
                disable_web_page_preview=True,
            )
        else:
            await msg.reply_text("Sticker ban gaya, lekin pack save nahi hua. Disha PM mein /start karke /own retry karo.")
    except Exception:
        log.exception("Quick sticker generation failed")
        await msg.reply_text("Sticker create nahi ho paaya. Thoda chhota text try karo.")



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
    msg = update.effective_message
    source = await _source_sticker(msg)
    if not source: return await msg.reply_text("Photo par reply karke /sticker bhejo.")
    try:
        data = await _photo_to_webp(context, source)
        sent = await msg.reply_sticker(data, emoji="✨")
        saved = await _save_to_personal_pack(context, update.effective_user, sent.sticker)
        if saved and saved.get("needs_start"):
            await msg.reply_text("Sticker ban gaya! Pack save karne ke liye Disha PM mein /start bhejo, phir /own use karo.")
        elif saved:
            await msg.reply_text(f"✅ Sticker saved to your Static pack #{saved['count']}\\n{saved['url']}", disable_web_page_preview=True)
        else:
            await msg.reply_text("Sticker ban gaya, lekin pack save nahi hua. Disha PM mein /start karke /own retry karo.")
    except Exception:
        log.exception("Photo-to-sticker conversion failed")
        await msg.reply_text("Is media ko sticker mein convert nahi kar paayi. Ek normal photo try karo.")


def _pack_name(user_id, bot_username):
    suffix = re.sub(r"[^A-Za-z0-9_]", "", (bot_username or "DishaBot").lstrip("@")) or "DishaBot"
    prefix = f"Disha_{user_id}"
    return f"{prefix}_by_{suffix}"[:64]


async def _save_to_personal_pack(context, user, sticker):
    if not sticker or getattr(sticker, "is_video", False) or getattr(sticker, "is_animated", False): return None
    bot_info = await context.bot.get_me()
    name = _pack_name(user.id, bot_info.username)
    title = f"{(user.first_name or 'User')[:42]}'s Disha Stickers"
    item = InputSticker(sticker=sticker.file_id, emoji_list=[getattr(sticker, "emoji", None) or "✨"], format="static")
    try:
        try: pack = await context.bot.get_sticker_set(name)
        except Exception:
            await context.bot.create_new_sticker_set(user_id=user.id, name=name, title=title[:64], stickers=[item], sticker_type="regular")
            pack = await context.bot.get_sticker_set(name)
            return {"count": len(pack.stickers), "url": f"https://t.me/addstickers/{name}"}
        await context.bot.add_sticker_to_set(user_id=user.id, name=name, sticker=item)
        pack = await context.bot.get_sticker_set(name)
        return {"count": len(pack.stickers), "url": f"https://t.me/addstickers/{name}"}
    except Exception as exc:
        if "PEER_ID_INVALID" in str(exc).upper():
            log.info("Sticker pack owner has not opened the bot in a private chat yet.")
            return {"needs_start": True}
        log.exception("Could not save sticker to personal pack")
        return None


async def kang_command(update, context):
    msg, user = update.effective_message, update.effective_user
    src = msg.reply_to_message.sticker if msg.reply_to_message else None
    if not src: return await msg.reply_text("Jis sticker ko save karna hai us par reply karke /own bhejo.")
    saved = await _save_to_personal_pack(context, user, src)
    if saved and saved.get("needs_start"):
        await msg.reply_text("Pack save ke liye Disha ko private chat mein open karke /start bhejo, phir /own retry karo.")
    elif saved and saved.get("limit_reached"):
        await msg.reply_text("Tumhara Static Pack Telegram ki 120-sticker limit tak pahunch gaya hai.")
    elif saved:
        await msg.reply_text(f"✅ Sticker saved to your Static pack #{saved['count']}\\n{saved['url']}", disable_web_page_preview=True)
    else:
        await msg.reply_text("Pack update nahi ho paaya. Animated/video stickers abhi supported nahi hain; static sticker try karo.")


async def pack_command(update, context):
    user = update.effective_user
    bot_info = await context.bot.get_me()
    name = _pack_name(user.id, bot_info.username)
    try:
        pack = await context.bot.get_sticker_set(name)
        await update.effective_message.reply_text(
            f"📦 <b>YOUR STICKER PACK</b>\n{len(pack.stickers)} stickers\nhttps://t.me/addstickers/{name}",
            parse_mode="HTML", disable_web_page_preview=True
        )
    except Exception:
        await update.effective_message.reply_text("Abhi tumhara pack nahi bana. Kisi sticker par reply karke /own use karo.")


async def delsticker_command(update, context):
    msg = update.effective_message
    user = update.effective_user
    src = msg.reply_to_message.sticker if msg.reply_to_message else None
    if not src:
        return await msg.reply_text("Pack se remove karne wale sticker par reply karke /delsticker bhejo.")
    bot_info = await context.bot.get_me()
    name = _pack_name(user.id, bot_info.username)
    try:
        if getattr(src, "set_name", None) != name:
            return await msg.reply_text("Ye sticker tumhare Disha personal pack ka nahi hai.")
        await context.bot.delete_sticker_from_set(src.file_id)
        await msg.reply_text("🗑️ Sticker pack se remove kar diya.")
    except Exception:
        log.exception("Sticker pack delete failed")
        await msg.reply_text("Sticker remove nahi hua. Ye sticker tumhare Disha pack ka hona chahiye.")


async def sticker_help(update, context):
    await update.effective_message.reply_text(
        "🎨 <b>DISHA STICKER STUDIO</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "<b>💬 USER QUOTE STICKER</b>\n"
        "<code>Reply to a user's message → /q r</code>\n"
        "User ki profile photo, display name aur replied message ek rounded quote sticker mein aayega.\n"
        "Profile photo available na ho toh initials show honge.\n\n"
        "<b>✨ TEXT STICKERS</b>\n"
        "<code>/q Hello</code> — gradient text sticker\n"
        "<code>/q red Hello</code> — red colour\n"
        "<code>/q blue Hello</code> — blue colour\n"
        "<code>/q green Hello</code> — green colour\n"
        "<code>/q pink Hello</code> — pink colour\n"
        "<code>/q red,blue,green Hello</code> — multi-colour gradient\n"
        "<code>Reply to text → /q</code> — replied text sticker\n"
        "<code>Reply to photo → /q</code> — photo sticker\n\n"
        "<b>📦 PERSONAL STICKER PACK</b>\n"
        "<code>/own</code> — reply to any static sticker to save it\n"
        "<code>/pack</code> — get your pack link\n"
        "<code>/delsticker</code> — remove a sticker from your own pack\n"
        "<code>/kang</code> and <code>/addsticker</code> — aliases for /own\n\n"
        "<b>⚠️ FIRST-TIME SETUP</b>\n"
        "Pack auto-save ke liye pehle Disha ko private chat mein open karke <code>/start</code> bhejo.\n"
        "Personal packs currently support static stickers only; animated/video stickers supported nahi hain.\n"
        "Use <code>/stickerhelp</code> to open this guide again.",
        parse_mode="HTML", disable_web_page_preview=True
    )


async def install_sticker_studio(application):
    """Register handlers and publish a separate, discoverable Sticker Studio command box."""
    handlers = {
        "q": q_command,
        "sticker": sticker_command,
        "kang": kang_command,
        "own": kang_command,
        "addsticker": kang_command,
        "pack": pack_command,
        "delsticker": delsticker_command,
        "stickerhelp": sticker_help,
    }
    for name, callback in handlers.items():
        application.add_handler(CommandHandler(name, callback))
    try:
        additions = [
            BotCommand("q", "create a text sticker"),
            BotCommand("sticker", "convert a replied photo to a sticker"),
            BotCommand("kang", "save a static sticker to your pack"),
            BotCommand("own", "save replied sticker to your personal pack"),
            BotCommand("addsticker", "add a static sticker to your pack"),
            BotCommand("pack", "open your personal sticker pack"),
            BotCommand("delsticker", "remove a sticker from your pack"),
            BotCommand("stickerhelp", "open the Sticker Studio help box"),
        ]
        for scope in (BotCommandScopeDefault(), BotCommandScopeAllPrivateChats(), BotCommandScopeAllGroupChats()):
            existing = await application.bot.get_my_commands(scope=scope)
            known = {command.command for command in existing}
            await application.bot.set_my_commands(
                list(existing) + [item for item in additions if item.command not in known],
                scope=scope,
            )
    except Exception:
        log.exception("Could not publish Sticker Studio commands")
