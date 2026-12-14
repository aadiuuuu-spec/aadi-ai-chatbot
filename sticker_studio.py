"""Disha Sticker Studio: quick text stickers, photo conversion and personal packs."""
import asyncio
import io
import re
import logging
import time
from PIL import Image, ImageDraw, ImageFont, ImageOps
from telegram import InputSticker, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import CommandHandler, CallbackQueryHandler, MessageHandler, filters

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


def _color_value(token):
    value = (token or "").strip().lower()
    if value in COLORS:
        return COLORS[value]
    if re.fullmatch(r"#?[0-9a-f]{6}", value):
        value = value.lstrip("#")
        return tuple(int(value[index:index + 2], 16) for index in (0, 2, 4))
    return None


def _is_color_token(token):
    return _color_value(token) is not None


def _color_args(args):
    tokens = list(args or [])
    rounded = bool(tokens and tokens[0].lower() in {"r", "round"})
    if rounded: tokens.pop(0)
    if tokens and tokens[0].lower().startswith("bg:"):
        background = _color_value(tokens[0][3:])
        if background:
            return [background], rounded, " ".join(tokens[1:]).strip(" ,"), False
    gradient = bool(tokens and tokens[0].lower() == "gradient")
    if gradient:
        tokens.pop(0)
        colors = []
        if tokens:
            values = [part for part in tokens[0].split(",") if part]
            parsed = [_color_value(value) for value in values]
            if values and all(parsed):
                colors = parsed[:5]
                tokens.pop(0)
        return colors or DEFAULT_COLORS, rounded, " ".join(tokens).strip(" ,"), True
    if tokens and _is_color_token(tokens[0]):
        return [_color_value(tokens[0])], rounded, " ".join(tokens[1:]).strip(" ,"), False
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



def _db(context):
    factory = context.application.bot_data.get("db_conn")
    return factory() if factory else None


def _setting(context, chat_id, key, default=None):
    connection = _db(context)
    if connection is None:
        return default
    with connection as c:
        row = c.execute("SELECT setting_value FROM quote_settings WHERE chat_id=? AND setting_key=?",
                        (chat_id, key)).fetchone()
    return row["setting_value"] if row else default


def _set_setting(context, chat_id, key, value):
    connection = _db(context)
    if connection is None:
        return False
    with connection as c:
        c.execute("INSERT INTO quote_settings(chat_id,setting_key,setting_value) VALUES(?,?,?) "
                  "ON CONFLICT(chat_id,setting_key) DO UPDATE SET setting_value=excluded.setting_value",
                  (chat_id, key, str(value)))
    return True


def _privacy_hidden(context, user_id):
    connection = _db(context)
    if connection is None:
        return False
    with connection as c:
        row = c.execute("SELECT hidden FROM quote_privacy WHERE user_id=?", (user_id,)).fetchone()
    return bool(row and row["hidden"])


async def _telegram_file_bytes(context, file_id):
    """Download a Telegram file with one bounded retry for transient network errors."""
    for attempt in range(2):
        try:
            telegram_file = await context.bot.get_file(file_id)
            return bytes(await telegram_file.download_as_bytearray())
        except (TimedOut, NetworkError, RetryAfter) as exc:
            if attempt:
                raise
            delay = min(max(float(getattr(exc, "retry_after", 0.4)), 0.2), 2.0)
            await asyncio.sleep(delay)


async def _quote_avatar_bytes(context, sender=None, sender_chat=None):
    """Use a short-lived in-memory cache for user and channel/group avatars."""
    bot_data = getattr(context, "bot_data", None)
    if bot_data is None:
        bot_data = getattr(getattr(context, "application", None), "bot_data", {})
    cache = bot_data.setdefault("quote_avatar_cache", {})
    cache_key = f"user:{sender.id}" if sender else (
        f"chat:{sender_chat.id}" if sender_chat else None
    )
    if not cache_key:
        return None
    cached = cache.get(cache_key)
    if cached and time.time() - cached[0] < 3600:
        return cached[1]
    try:
        file_id = None
        if sender:
            photos = await context.bot.get_user_profile_photos(user_id=sender.id, limit=1)
            if photos.total_count and photos.photos:
                file_id = photos.photos[0][-1].file_id
        elif sender_chat and getattr(sender_chat, "photo", None):
            photo = sender_chat.photo
            file_id = getattr(photo, "big_file_id", None) or getattr(photo, "small_file_id", None)
        avatar = await _telegram_file_bytes(context, file_id) if file_id else None
        if avatar:
            if len(cache) >= 256:
                cache.pop(next(iter(cache)))
            cache[cache_key] = (time.time(), avatar)
        return avatar
    except Exception:
        log.info("Quote profile photo unavailable; using initials fallback", exc_info=True)
        return None


async def _reply_sticker_with_retry(message, data, emoji):
    for attempt in range(2):
        try:
            return await message.reply_sticker(data, emoji=emoji)
        except (TimedOut, NetworkError, RetryAfter) as exc:
            if attempt:
                raise
            delay = min(max(float(getattr(exc, "retry_after", 0.4)), 0.2), 2.0)
            await asyncio.sleep(delay)


async def _is_chat_admin(context, chat_id, user_id):
    if chat_id > 0:
        return True
    try:
        member = await context.bot.get_chat_member(chat_id, user_id)
        return member.status in ("administrator", "creator")
    except Exception:
        return False


async def privacy_command(update, context):
    user = update.effective_user
    connection = _db(context)
    if connection is None:
        return await update.effective_message.reply_text("Privacy settings are temporarily unavailable.")
    with connection as c:
        row = c.execute("SELECT hidden FROM quote_privacy WHERE user_id=?", (user.id,)).fetchone()
        hidden = not bool(row and row["hidden"])
        c.execute("INSERT INTO quote_privacy(user_id,hidden) VALUES(?,?) "
                  "ON CONFLICT(user_id) DO UPDATE SET hidden=excluded.hidden",
                  (user.id, int(hidden)))
    await update.effective_message.reply_text(
        "Your quote privacy is " + ("on. Your name and photo will be hidden in new quotes."
                                   if hidden else "off. Your name and photo may appear in new quotes.")
    )


async def hidden_command(update, context):
    msg, chat, user = update.effective_message, update.effective_chat, update.effective_user
    if chat.type not in ("group", "supergroup"):
        return await msg.reply_text("Use /privacy in private chat to hide your own identity.")
    if not await _is_chat_admin(context, chat.id, user.id):
        return await msg.reply_text("Only group admins can change this setting.")
    value = "off" if _setting(context, chat.id, "hidden", "off") == "on" else "on"
    _set_setting(context, chat.id, "hidden", value)
    await msg.reply_text("Group-wide anonymous quotes are now " + value + ".")


async def _make_quote_sticker(context, replied, requester=None, plain_text=None,
                             bubble_color=None, include_reply_preview=False,
                             hide_author=False):
    sender = getattr(replied, "from_user", None) if replied else requester
    sender_chat = getattr(replied, "sender_chat", None) if replied else None
    if hide_author or (sender and _privacy_hidden(context, sender.id)):
        sender = None
        sender_name = "Anonymous"
    else:
        sender_name = getattr(sender, "full_name", None) or (
            getattr(sender_chat, "title", None) if sender_chat else None
        ) or "Telegram User"

    # Media is rendered on its own: caption and sender text are deliberately ignored.
    media_bytes = None
    if replied:
        photo = getattr(replied, "photo", None)
        animation = getattr(replied, "animation", None)
        video = getattr(replied, "video", None)
        video_note = getattr(replied, "video_note", None)
        if photo:
            media_bytes = await _telegram_file_bytes(context, photo[-1].file_id)
        elif animation or video or video_note:
            media = animation or video or video_note
            thumb = getattr(media, "thumbnail", None) or getattr(media, "thumb", None)
            if thumb:
                media_bytes = await _telegram_file_bytes(context, thumb.file_id)
            elif animation:
                media_bytes = await _telegram_file_bytes(context, animation.file_id)
            else:
                raise ValueError("This video has no Telegram preview frame")
        if media_bytes:
            return render_quote_sticker(
                "", sender_name, None, photo_bytes=media_bytes, image_only=True
            )

    quote_text = plain_text if plain_text is not None else (
        getattr(replied, "text", None) or getattr(replied, "caption", None) or ""
    )
    if not quote_text and replied:
        if getattr(replied, "sticker", None):
            quote_text = "Sent a sticker"
        elif getattr(replied, "voice", None):
            quote_text = "Shared a voice message"
        elif getattr(replied, "audio", None):
            quote_text = "Shared an audio file"
        elif getattr(replied, "document", None):
            quote_text = "Shared a file"
        elif getattr(replied, "location", None) or getattr(replied, "venue", None):
            quote_text = "Shared a location"
        elif getattr(replied, "contact", None):
            quote_text = "Shared a contact"
        elif getattr(replied, "poll", None):
            quote_text = "Shared a poll"
        else:
            quote_text = "Shared a message"

    avatar_bytes = await _quote_avatar_bytes(context, sender=sender, sender_chat=sender_chat)
    reply_preview = ""
    parent = getattr(replied, "reply_to_message", None) if replied else None
    if include_reply_preview and parent:
        parent_text = getattr(parent, "text", None) or getattr(parent, "caption", None)
        reply_preview = parent_text or ("Photo" if getattr(parent, "photo", None) else "Media message")
        parent_sender = getattr(getattr(parent, "from_user", None), "full_name", None)
        if parent_sender:
            reply_preview = f"{parent_sender}: {reply_preview}"

    return render_quote_sticker(
        quote_text, sender_name, avatar_bytes,
        reply_preview=reply_preview, bubble_color=bubble_color,
    )


def _parse_q_args(args):
    """Parse only the four supported Q variants, case-insensitively."""
    if isinstance(args, str):
        tokens = args.strip().split()
    else:
        tokens = [part for value in (args or []) for part in str(value).strip().split()]
    tokens = [token.lower() for token in tokens if token.strip()]
    include_reply = "r" in tokens
    if include_reply:
        tokens.remove("r")
    if len(tokens) > 1 or (tokens and tokens[0] != "blue"):
        raise ValueError("Unsupported Q options")
    color = tuple(COLORS["blue"]) + (255,) if tokens else None
    return include_reply, color


async def q_command(update, context):
    """Create a quote sticker; saving is always a separate /own action."""
    msg, user, chat = update.effective_message, update.effective_user, update.effective_chat
    if not msg or not user or not chat:
        return
    target = getattr(msg, "reply_to_message", None)
    if not target:
        return await msg.reply_text(
            "Reply to a text, photo, video or GIF with /q.\n"
            "Use /q blue, /q r or /q r blue for options."
        )
    try:
        include_reply, bubble_color = _parse_q_args(getattr(context, "args", None))
    except ValueError:
        return await msg.reply_text("Use only /q, /q blue, /q r or /q r blue.")
    hidden = _setting(context, chat.id, "hidden", "off") == "on"
    try:
        data = await _make_quote_sticker(
            context, target, requester=user, bubble_color=bubble_color,
            include_reply_preview=include_reply, hide_author=hidden,
        )
        await _reply_sticker_with_retry(msg, data, "💬")
    except MissingGlyphError:
        log.exception("Quote font fallback failed")
        await msg.reply_text("Some characters could not be rendered. Try again with standard text.")
    except Exception:
        log.exception("Quote sticker generation failed")
        await msg.reply_text("Quote sticker could not be created. Check the bot logs and try again.")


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
        await msg.reply_sticker(data, emoji="✨")
        await msg.reply_text("Sticker ready. Pack mein save karne ke liye is sticker par reply karke /own bhejo.")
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




def _sticker_menu_keyboard(section="home"):
    if section == "home":
        return InlineKeyboardMarkup([
            [InlineKeyboardButton("💬 Quote Maker", callback_data="sticker:quote")],
            [InlineKeyboardButton("📦 My Pack", callback_data="sticker:pack")],
        ])
    return InlineKeyboardMarkup([[InlineKeyboardButton("‹ Back", callback_data="sticker:home")]])


async def sticker_menu_callback(update, context):
    query = update.callback_query
    section = query.data.split(":", 1)[1]
    panels = {
        "home": "✦ <b>DISHA STICKER STUDIO</b> ✦\nCreate a quote sticker from any replied message.",
        "quote": (
            "💬 <b>QUOTE MAKER</b>\n"
            "<code>Reply + /q</code> — default quote\n"
            "<code>Reply + /q blue</code> — blue card\n"
            "<code>Reply + /q r</code> — include parent reply\n"
            "<code>Reply + /q r blue</code> — parent preview + blue card\n\n"
            "Supports text, photos, videos and GIF messages.\n"
            "Use <code>/own</code> on the generated sticker to save it."
        ),
        "pack": (
            "📦 <b>PERSONAL STICKER PACK</b>\n"
            "<code>/own</code> — save a replied sticker\n"
            "<code>/pack</code> — open your pack\n"
            "<code>/delsticker</code> — remove a sticker"
        ),
    }
    if section not in panels:
        section = "home"
    await query.answer()
    await query.edit_message_text(
        panels[section], parse_mode="HTML",
        reply_markup=_sticker_menu_keyboard(section)
    )


async def sticker_help(update, context):
    await update.effective_message.reply_text(
        "✦ <b>DISHA STICKER STUDIO</b> ✦\n"
        "Reply to a message and use one of these quote options:\n"
        "• <code>/q</code> — default quote\n"
        "• <code>/q blue</code> — blue background\n"
        "• <code>/q r</code> — include parent reply\n"
        "• <code>/q r blue</code> — parent preview + blue background\n\n"
        "Photo conversion and pack tools are unchanged.",
        parse_mode="HTML",
        reply_markup=_sticker_menu_keyboard(),
        disable_web_page_preview=True,
    )


def register_sticker_studio_handlers(application):
    """Register supported Q options and existing non-Q pack commands."""
    handlers = {
        "q": q_command, "sticker": sticker_command, "own": kang_command,
        "pack": pack_command, "delsticker": delsticker_command, "qd": delsticker_command,
        "stickerhelp": sticker_help, "privacy": privacy_command, "hidden": hidden_command,
    }
    for name, callback in handlers.items():
        application.add_handler(CommandHandler(name, callback))
    application.add_handler(CallbackQueryHandler(sticker_menu_callback, pattern=r"^sticker:"))


def is_private_stickerpack_start(args, chat_type):
    """Recognize only the private-chat deep link used for first-time pack setup."""
    return bool(args and args[0] == "stickerpack" and chat_type == "private")
