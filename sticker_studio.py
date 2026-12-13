"""Disha Sticker Studio: quick text stickers, photo conversion and personal packs."""
import io
import re
import logging
from PIL import Image, ImageDraw, ImageFont, ImageOps
from telegram import InputSticker, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import CommandHandler

log = logging.getLogger("disha.stickers")

from telegram.error import BadRequest, Forbidden, NetworkError, RetryAfter, TimedOut
from ui.theme import DEFAULT_GRADIENT, SOLID_COLORS
from ui.render import MissingGlyphError, _clean_quote_text, render_quote_sticker, render_text_sticker
from ui import messages as sticker_messages

COLORS = {name: color[:3] for name, color in SOLID_COLORS.items()}
DEFAULT_COLORS = [color[:3] for color in DEFAULT_GRADIENT]


def _pack_button(url):
    return InlineKeyboardMarkup([[InlineKeyboardButton("👉 Open sticker pack", url=url)]])


def _saved_pack_text(count, created=False):
    if created:
        return (
            "✨ New Static pack #1 created & sticker saved!\n"
            f"📦 Your pack now has {int(count)} sticker(s).\n"
            "⚡ It can take 2–3 mins to reflect."
        )
    return (
        "✅ Sticker saved to your Static pack #1\n"
        f"📦 Your pack now has {int(count)} sticker(s).\n"
        "⚡ It can take 2–3 mins to reflect."
    )


def _wrap(draw, text, font, max_width):
    lines, current = [], ""
    for word in re.findall(r"\S+", text or ""):
        chunk = ""
        for char in word:
            candidate = chunk + char
            if chunk and draw.textbbox((0, 0), candidate, font=font)[2] > max_width:
                if current:
                    lines.append(current)
                    current = ""
                lines.append(chunk)
                chunk = char
            else:
                chunk = candidate
        if chunk:
            candidate = (current + " " + chunk).strip()
            if current and draw.textbbox((0, 0), candidate, font=font)[2] > max_width:
                lines.append(current)
                current = chunk
            else:
                current = candidate
    if current: lines.append(current)
    return lines


def _color_args(args):
    tokens = list(args or [])
    rounded = bool(tokens and tokens[0].lower() == "r")
    if rounded: tokens.pop(0)
    gradient = bool(tokens and tokens[0].lower() == "gradient")
    if gradient:
        tokens.pop(0)
        colors = []
        if tokens:
            names = [part.lower() for part in tokens[0].split(",") if part]
            if names and all(name in COLORS for name in names):
                colors = [COLORS[name] for name in names[:5]]
                tokens.pop(0)
        return colors or DEFAULT_COLORS, rounded, " ".join(tokens).strip(" ,"), True
    if tokens and tokens[0].lower() in COLORS:
        return [COLORS[tokens[0].lower()]], rounded, " ".join(tokens[1:]).strip(" ,"), False
    return None, rounded, " ".join(tokens).strip(), False


def _missing_pack(exc):
    msg = str(exc).upper()
    return isinstance(exc, BadRequest) and any(
        key in msg for key in ("STICKERSET_INVALID", "STICKERSET_NOT_FOUND",
                               "STICKER SET NOT FOUND", "STICKER SET INVALID")
    )


def _pack_full(exc):
    msg = str(exc).upper()
    return isinstance(exc, BadRequest) and any(
        key in msg for key in ("STICKERSET_FULL", "STICKER SET IS FULL",
                               "120 STICKERS", "TOO MANY STICKERS")
    )


async def _make_quote_sticker(context, replied, requester=None, plain_text=None, bubble_color=None, gradient_colors=None):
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
        except (BadRequest, Forbidden):
            log.info("Quote profile photo unavailable; using initials fallback", exc_info=True)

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
        reply_preview = quoted.text or quoted.caption or ("Photo" if quoted.photo else "Media message")
        reply_sender = getattr(quoted.from_user, "full_name", None) if quoted.from_user else ""
        if reply_sender:
            reply_preview = f"{reply_sender}: {reply_preview}"

    return render_quote_sticker(
        quote_text, sender_name, avatar_bytes,
        photo_bytes=photo_bytes, reply_preview=reply_preview,
        bubble_color=bubble_color, gradient_colors=gradient_colors,
    )


async def q_command(update, context):
    msg, user = update.effective_message, update.effective_user
    if not msg or not user:
        return

    replied = msg.reply_to_message
    args = context.args or []
    quote_mode = bool(args and args[0].lower() == "r")

    if quote_mode and not replied:
        return await msg.reply_text(
            "Reply to a message and use /q r to create its quote sticker.",
        )

    colors, rounded, text, gradient = _color_args(args[1:] if quote_mode else args)
    bubble_color = tuple(colors[0]) + (255,) if colors and not gradient else None
    gradient_colors = colors if gradient else None
    if quote_mode:
        target = replied
        plain_text = None
    elif replied and not text:
        target = replied
        plain_text = None
    else:
        target = None
        plain_text = text

    if target is None and not plain_text:
        return await msg.reply_text(
            "DISHA QUOTE STICKER\n"
            "Reply to a message and use /q or /q r.\n"
            "Use /q Your text to create a quote card.",
        )

    try:
        data = await _make_quote_sticker(
            context,
            target,
            requester=user,
            plain_text=plain_text,
            bubble_color=bubble_color,
            gradient_colors=gradient_colors,
        )
        sent = await msg.reply_sticker(data, emoji="💬")
        saved = await _save_to_personal_pack(context, user, sent.sticker)
        if saved and saved.get("needs_start"):
            url = saved["private_url"]
            await msg.reply_text(
                sticker_messages.needs_private_start(url)[0],
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("OPEN DISHA", url=url)]]),
            )
        elif saved and saved.get("limit_reached"):
            await msg.reply_text("Tumhara Static Pack Telegram ki 120-sticker limit tak pahunch gaya hai.")
        elif saved and saved.get("url"):
            await msg.reply_text(
                _saved_pack_text(saved["count"], saved.get("created", False)),
                reply_markup=_pack_button(saved["url"]),
                disable_web_page_preview=True,
            )
        else:
            await msg.reply_text("Quote sticker ban gaya! Auto-save nahi ho paaya. Sticker par reply karke /own bhejo.")
    except MissingGlyphError:
        await msg.reply_text("is text ka font abhi supported nahi hai — emoji ya script abhi supported nahi hai.")
    except Exception as exc:
        log.exception("Quote sticker generation failed")
        await msg.reply_text(f"Quote sticker nahi ban paaya: {str(exc)[:180]}")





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
    if not source:
        return await msg.reply_text("Photo par reply karke /sticker bhejo.")
    try:
        data = await _photo_to_webp(context, source)
        sent = await msg.reply_sticker(data, emoji="✨")
        saved = await _save_to_personal_pack(context, update.effective_user, sent.sticker)
        if saved and saved.get("needs_start"):
            url = saved["private_url"]
            await msg.reply_text(
                sticker_messages.needs_private_start(url)[0],
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("OPEN DISHA", url=url)]]),
            )
        elif saved and saved.get("url"):
            await msg.reply_text(
                _saved_pack_text(saved["count"], saved.get("created", False)),
                reply_markup=_pack_button(saved["url"]),
                disable_web_page_preview=True,
            )
        else:
            await msg.reply_text("Sticker ban gaya, lekin pack save nahi hua. /pack se status check karo aur /own retry karo.")
    except Exception:
        log.exception("Photo-to-sticker conversion failed")
        await msg.reply_text("Is media ko sticker mein convert nahi kar paayi. Ek normal photo try karo.")


def _pack_name(user_id, bot_username):
    suffix = re.sub(r"[^A-Za-z0-9_]", "", (bot_username or "DishaBot").lstrip("@")) or "DishaBot"
    prefix = f"Disha_{user_id}"
    return f"{prefix}_by_{suffix}"[:64]


async def _save_to_personal_pack(context, user, sticker):
    if not sticker or getattr(sticker, "is_video", False) or getattr(sticker, "is_animated", False):
        return {"unsupported": True}
    bot_info = None
    try:
        bot_info = await context.bot.get_me()
        name = _pack_name(user.id, bot_info.username)
        title = f"{(user.first_name or 'User')[:42]}'s Disha Stickers"
        item = InputSticker(sticker=sticker.file_id,
                            emoji_list=[getattr(sticker, "emoji", None) or "✨"],
                            format="static")
        try:
            pack = await context.bot.get_sticker_set(name)
        except BadRequest as exc:
            if not _missing_pack(exc): raise
            await context.bot.create_new_sticker_set(
                user_id=user.id, name=name, title=title[:64],
                stickers=[item], sticker_type="regular")
            pack = await context.bot.get_sticker_set(name)
            return {"count": len(pack.stickers), "url": f"https://t.me/addstickers/{name}", "created": True}
        await context.bot.add_sticker_to_set(user_id=user.id, name=name, sticker=item)
        pack = await context.bot.get_sticker_set(name)
        return {"count": len(pack.stickers), "url": f"https://t.me/addstickers/{name}", "created": False}
    except BadRequest as exc:
        if "PEER_ID_INVALID" in str(exc).upper() and bot_info:
            return {"needs_start": True, "private_url": f"https://t.me/{bot_info.username}?start=stickerpack"}
        if _pack_full(exc): return {"limit_reached": True}
        log.warning("Telegram rejected sticker pack operation: %s", exc)
        return {"telegram_error": True}
    except (RetryAfter, TimedOut, NetworkError):
        log.warning("Temporary Telegram failure during sticker pack operation", exc_info=True)
        return {"temporary_error": True}
    except Forbidden:
        log.warning("Sticker pack operation forbidden by Telegram", exc_info=True)
        return {"telegram_error": True}


async def kang_command(update, context):
    msg, user = update.effective_message, update.effective_user
    src = msg.reply_to_message.sticker if msg.reply_to_message else None
    if not src:
        return await msg.reply_text("Jis sticker ko save karna hai us par reply karke /own bhejo.")
    saved = await _save_to_personal_pack(context, user, src)
    if saved and saved.get("needs_start"):
        url = saved["private_url"]
        await msg.reply_text(
            sticker_messages.needs_private_start(url)[0],
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("OPEN DISHA", url=url)]]),
        )
    elif saved and saved.get("limit_reached"):
        await msg.reply_text("Tumhara Static Pack Telegram ki 120-sticker limit tak pahunch gaya hai.")
    elif saved and saved.get("url"):
        await msg.reply_text(
            _saved_pack_text(saved["count"], saved.get("created", False)),
            reply_markup=_pack_button(saved["url"]),
            disable_web_page_preview=True,
        )
    else:
        await msg.reply_text("Pack update nahi ho paaya. Animated/video stickers abhi supported nahi hain; static sticker try karo.")


async def pack_command(update, context):
    user = update.effective_user
    try:
        bot_info = await context.bot.get_me()
        name = _pack_name(user.id, bot_info.username)
        pack = await context.bot.get_sticker_set(name)
        url = f"https://t.me/addstickers/{name}"
        await update.effective_message.reply_text(
            f"📦 Your Static pack has {len(pack.stickers)} stickers.",
            reply_markup=_pack_button(url),
            disable_web_page_preview=True)
    except BadRequest as exc:
        if _missing_pack(exc):
            await update.effective_message.reply_text(sticker_messages.pack_empty(), parse_mode="HTML")
        else:
            log.warning("Telegram rejected pack lookup: %s", exc)
            await update.effective_message.reply_text(sticker_messages.pack_unavailable(), parse_mode="HTML")
    except (RetryAfter, TimedOut, NetworkError, Forbidden):
        log.warning("Telegram pack lookup unavailable", exc_info=True)
        await update.effective_message.reply_text(sticker_messages.pack_unavailable(), parse_mode="HTML")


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
            return await msg.reply_text(sticker_messages.sticker_not_owned())
        await context.bot.delete_sticker_from_set(src.file_id)
        await msg.reply_text(sticker_messages.sticker_removed(), parse_mode="HTML")
    except BadRequest as exc:
        log.warning("Telegram rejected sticker deletion: %s", exc)
        await msg.reply_text("Sticker remove nahi hua. Confirm karo ki woh tumhare personal pack mein hai.")
    except (RetryAfter, TimedOut, NetworkError):
        log.warning("Temporary Telegram failure during sticker deletion", exc_info=True)
        await msg.reply_text(sticker_messages.generic_telegram_error("remove this sticker"), parse_mode="HTML")
    except Forbidden:
        await msg.reply_text("Bot ko is sticker ko remove karne ki permission nahi mili.")


async def sticker_help(update, context):
    await update.effective_message.reply_text(
        "🎨 <b>DISHA STICKER STUDIO</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "<b>💬 USER QUOTE STICKER</b>\n"
        "<code>Reply to a user's message → /q r</code>\n"
        "User ki profile photo, display name aur replied message ek rounded quote sticker mein aayega.\n"
        "Profile photo available na ho toh initials show honge.\n\n"
        "<b>✨ TEXT STICKERS</b>\n"
        "<code>/q Hello</code> — dark quote-card sticker\n"
        "<code>/q red Hello</code> — solid red bubble\n"
        "<code>/q blue Hello</code> — solid blue bubble\n"
        "<code>/q green Hello</code> — solid green bubble\n"
        "<code>/q pink Hello</code> — solid pink bubble\n"
        "<code>/q gradient blue,pink Hello</code> — explicit gradient bubble\n"
        "<code>Reply to text → /q</code> — replied text sticker\n"
        "<code>Reply to photo → /q</code> — photo sticker\n\n"
        "<b>📦 PERSONAL STICKER PACK</b>\n"
        "<code>/own</code> — reply to any static sticker to save it\n"
        "<code>/pack</code> — get your pack link\n"
        "<code>/delsticker</code> — remove a sticker from your own pack\n"
        "<code>/kang</code> and <code>/addsticker</code> — aliases for /own\n\n"
        "<b>⚠️ FIRST-TIME SETUP</b>\n"
        "Pack save ke liye group mein OPEN DISHA button dabao, private chat mein START press karo, phir command retry karo.\n"
        "Personal packs currently support static stickers only; animated/video stickers supported nahi hain.\n"
        "Default /q hamesha dark bubble hai. Gradient sirf explicit <code>gradient</code> option se chalega.\n\n"
        "Use <code>/stickerhelp</code> to open this guide again.",
        parse_mode="HTML", disable_web_page_preview=True
    )


def is_private_stickerpack_start(args, chat_type):
    """Recognize only the private-chat deep link used for first-time pack setup."""
    return bool(args and args[0] == "stickerpack" and chat_type == "private")


def register_sticker_studio_handlers(application):
    """Register all eight Sticker Studio commands before the application starts."""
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
