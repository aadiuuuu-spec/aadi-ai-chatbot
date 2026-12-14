"""Disha Sticker Studio: quick text stickers, photo conversion and personal packs."""
import asyncio
import io
import re
import logging
import time
import uuid
from html import escape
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


def _save_quote(context, chat_id, message_id, author_id, author_name, quote_text, sticker_file_id):
    connection = _db(context)
    if connection is None:
        return None
    quote_id = uuid.uuid4().hex[:10]
    with connection as c:
        c.execute("INSERT INTO quote_stickers(id,chat_id,message_id,author_id,author_name,quote_text,"
                  "sticker_file_id,created_at,rating_sum,rating_count) VALUES(?,?,?,?,?,?,?,?,0,0)",
                  (quote_id, chat_id, message_id, author_id, author_name, quote_text,
                   sticker_file_id, time.time()))
    return quote_id


def _rating_keyboard(quote_id):
    return InlineKeyboardMarkup([[
        InlineKeyboardButton(f"{score} ⭐", callback_data=f"qrate:{quote_id}:{score}")
        for score in range(1, 6)
    ]])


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


async def qcolor_command(update, context):
    msg, chat, user = update.effective_message, update.effective_chat, update.effective_user
    current = _setting(context, chat.id, "color", "black")
    if not context.args:
        return await msg.reply_text(
            f"QUOTE COLOUR\nCurrent: {current}\nAvailable: {', '.join(sorted(COLORS))}\n"
            "Use /qcolor blue or /qcolor default."
        )
    value = context.args[0].lower()
    if value == "default":
        value = "black"
    if value not in COLORS:
        return await msg.reply_text("Unknown colour. Choose: " + ", ".join(sorted(COLORS)))
    if not await _is_chat_admin(context, chat.id, user.id):
        return await msg.reply_text("Only group admins can change the default quote colour.")
    _set_setting(context, chat.id, "color", value)
    await msg.reply_text(f"Default quote colour set to {value}.")


async def qemoji_command(update, context):
    msg, chat, user = update.effective_message, update.effective_chat, update.effective_user
    current = _setting(context, chat.id, "emoji", "💬")
    if not context.args:
        return await msg.reply_text(f"Current sticker emoji: {current}\nUse /qemoji ✨ to change it.")
    if not await _is_chat_admin(context, chat.id, user.id):
        return await msg.reply_text("Only group admins can change the default sticker emoji.")
    emoji = context.args[0].strip()
    if len(emoji) > 8 or any(ch.isspace() or ch in "<>&" for ch in emoji):
        return await msg.reply_text("Send one emoji only. Example: /qemoji ✨")
    _set_setting(context, chat.id, "emoji", emoji)
    await msg.reply_text(f"Quote sticker emoji changed to {emoji}.")


async def qb_command(update, context):
    msg = update.effective_message
    if context.args and context.args[0].lower() not in {"twemoji", "telegram"}:
        return await msg.reply_text("Only the bundled Twemoji artwork is available in this build.")
    await msg.reply_text("Emoji artwork: Twemoji. Other emoji brands are not bundled yet.")


async def qrate_command(update, context):
    msg, chat, user = update.effective_message, update.effective_chat, update.effective_user
    current = _setting(context, chat.id, "rating", "off")
    if not context.args:
        return await msg.reply_text(f"Quote ratings are {current}. Use /qrate on or /qrate off.")
    value = context.args[0].lower()
    if value not in {"on", "off"}:
        return await msg.reply_text("Use /qrate on or /qrate off.")
    if not await _is_chat_admin(context, chat.id, user.id):
        return await msg.reply_text("Only group admins can change quote ratings.")
    _set_setting(context, chat.id, "rating", value)
    await msg.reply_text(f"Quote ratings turned {value}.")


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


async def qtop_command(update, context):
    chat = update.effective_chat
    connection = _db(context)
    if connection is None:
        return await update.effective_message.reply_text("Quote rankings are temporarily unavailable.")
    with connection as c:
        rows = c.execute(
            "SELECT id,author_name,quote_text,rating_sum,rating_count FROM quote_stickers "
            "WHERE chat_id=? ORDER BY CASE WHEN rating_count=0 THEN 0 "
            "ELSE CAST(rating_sum AS REAL)/rating_count END DESC,rating_count DESC,created_at DESC LIMIT 5",
            (chat.id,),
        ).fetchall()
    if not rows:
        return await update.effective_message.reply_text("No saved quotes yet. Create one with /q rate.")
    lines = ["TOP QUOTES"]
    for i, row in enumerate(rows, 1):
        avg = row["rating_sum"] / row["rating_count"] if row["rating_count"] else 0
        snippet = (row["quote_text"] or "Media quote").replace("\n", " ")[:90]
        lines.append(f"{i}. {escape(str(row['author_name']))} — {escape(str(snippet))} ({avg:.1f}/5) · /q_{row['id']}")
    await update.effective_message.reply_text("\n".join(lines))


async def qrand_command(update, context):
    connection = _db(context)
    if connection is None:
        return await update.effective_message.reply_text("Saved quotes are temporarily unavailable.")
    with connection as c:
        row = c.execute("SELECT sticker_file_id FROM quote_stickers WHERE chat_id=? "
                        "ORDER BY RANDOM() LIMIT 1", (update.effective_chat.id,)).fetchone()
    if not row:
        return await update.effective_message.reply_text("No saved quotes yet. Create one with /q.")
    await update.effective_message.reply_sticker(row["sticker_file_id"])


async def qfind_command(update, context):
    msg, chat = update.effective_message, update.effective_chat
    query = " ".join(context.args or []).strip()
    if not query:
        return await msg.reply_text("Usage: /qfind words to search")
    connection = _db(context)
    if connection is None:
        return await msg.reply_text("Quote search is temporarily unavailable.")
    pattern = "%" + query[:80] + "%"
    with connection as c:
        rows = c.execute("SELECT id,author_name,quote_text FROM quote_stickers WHERE chat_id=? "
                         "AND (quote_text LIKE ? OR author_name LIKE ?) ORDER BY created_at DESC LIMIT 8",
                         (chat.id, pattern, pattern)).fetchall()
    if not rows:
        return await msg.reply_text("No saved quotes matched that search.")
    lines = ["QUOTE SEARCH"]
    for row in rows:
        lines.append(f"• {escape(str(row['author_name']))}: {escape(str((row['quote_text'] or 'Media quote')[:100]))} · /q_{row['id']}")
    await msg.reply_text("\n".join(lines))


async def quote_by_id(update, context):
    msg = update.effective_message
    match = re.search(r"/q_([a-f0-9]{10})(?:@\w+)?", msg.text or "", re.I)
    if not match:
        return
    connection = _db(context)
    if connection is None:
        return await msg.reply_text("Saved quotes are temporarily unavailable.")
    with connection as c:
        row = c.execute("SELECT sticker_file_id FROM quote_stickers WHERE id=? AND chat_id=?",
                        (match.group(1), update.effective_chat.id)).fetchone()
    if not row:
        return await msg.reply_text("That quote was not found in this chat.")
    await msg.reply_sticker(row["sticker_file_id"])


async def quote_rating_callback(update, context):
    query = update.callback_query
    try:
        _, quote_id, score_text = query.data.split(":")
        score = int(score_text)
        if score not in range(1, 6):
            raise ValueError("invalid score")
        connection = _db(context)
        if connection is None:
            return await query.answer("Ratings are unavailable.", show_alert=True)
        with connection as c:
            if not c.execute("SELECT id FROM quote_stickers WHERE id=?", (quote_id,)).fetchone():
                return await query.answer("Quote not found.", show_alert=True)
            c.execute("INSERT INTO quote_ratings(quote_id,user_id,rating) VALUES(?,?,?) "
                      "ON CONFLICT(quote_id,user_id) DO UPDATE SET rating=excluded.rating",
                      (quote_id, query.from_user.id, score))
            totals = c.execute("SELECT COALESCE(SUM(rating),0) AS total,COUNT(*) AS amount "
                               "FROM quote_ratings WHERE quote_id=?", (quote_id,)).fetchone()
            c.execute("UPDATE quote_stickers SET rating_sum=?,rating_count=? WHERE id=?",
                      (totals["total"], totals["amount"], quote_id))
        await query.answer(f"Your rating: {score}/5")
    except Exception:
        log.exception("Quote rating callback failed")
        await query.answer("Could not save your rating.", show_alert=True)

async def _make_quote_sticker(context, replied, requester=None, plain_text=None, bubble_color=None, gradient_colors=None, text_color=None, include_reply_preview=False, hide_author=False, sender_name_override=None):
    sender = replied.from_user if replied else requester
    forwarded_name = None
    origin = getattr(replied, "forward_origin", None) if replied else None
    if origin:
        forwarded_user = getattr(origin, "sender_user", None)
        forwarded_name = getattr(origin, "sender_user_name", None)
        forwarded_chat = getattr(origin, "sender_chat", None) or getattr(origin, "chat", None)
        if forwarded_user:
            sender = forwarded_user
        elif forwarded_chat:
            forwarded_name = getattr(forwarded_chat, "title", None) or forwarded_name
    if hide_author or (sender and _privacy_hidden(context, sender.id)):
        sender = None
        sender_name = "Anonymous"
    else:
        sender_name = getattr(sender, "full_name", None) if sender else forwarded_name
    if not sender_name and replied and replied.sender_chat:
        sender_name = replied.sender_chat.title
    sender_name = sender_name_override or sender_name or "Telegram User"
    if not sender_name_override and include_reply_preview and sender and getattr(sender, "username", None):
        sender_name = f"{sender_name} (@{sender.username})"

    quote_text = plain_text if plain_text is not None else (replied.text or replied.caption or "")
    if replied and not quote_text and not replied.photo:
        if replied.sticker:
            quote_text = "Sent a sticker"
        elif replied.video or replied.animation or getattr(replied, "video_note", None):
            quote_text = "Shared a video"
        elif replied.voice:
            quote_text = "Shared a voice message"
        elif replied.audio:
            quote_text = "Shared an audio file"
        elif replied.document:
            quote_text = f"Shared a file: {replied.document.file_name or 'document'}"
        elif replied.location or replied.venue:
            quote_text = "Shared a location"
        elif replied.contact:
            quote_text = "Shared a contact"
        elif replied.poll:
            quote_text = "Shared a poll"
        else:
            quote_text = "Shared a message"

    sender_chat = (
        getattr(replied, "sender_chat", None) if replied else None
    ) or (forwarded_chat if origin else None)
    avatar_bytes = await _quote_avatar_bytes(context, sender=sender, sender_chat=sender_chat)

    photo_bytes = None
    if replied and replied.photo:
        try:
            photo_bytes = await _telegram_file_bytes(context, replied.photo[-1].file_id)
        except Exception as exc:
            raise ValueError("Could not download the replied photo after retrying") from exc

    reply_preview = ""
    if include_reply_preview and replied and replied.reply_to_message:
        quoted = replied.reply_to_message
        reply_preview = quoted.text or quoted.caption or ("Photo" if quoted.photo else "Media message")
        reply_sender = getattr(quoted.from_user, "full_name", None) if quoted.from_user else ""
        if reply_sender:
            reply_preview = f"{reply_sender}: {reply_preview}"

    if origin:
        sender_subtitle = "Forwarded message"
    elif replied and replied.sender_chat:
        sender_subtitle = "Channel / group post"
    elif sender and getattr(sender, "is_bot", False):
        sender_subtitle = "Bot message"
    else:
        sender_subtitle = "Telegram message"

    return render_quote_sticker(
        quote_text, sender_name, avatar_bytes,
        photo_bytes=photo_bytes, reply_preview=reply_preview,
        bubble_color=bubble_color, gradient_colors=gradient_colors,
        text_color=text_color, sender_subtitle=sender_subtitle,
    )



async def q_command(update, context):
    msg, user, chat = update.effective_message, update.effective_user, update.effective_chat
    if not msg or not user or not chat:
        return
    replied = msg.reply_to_message
    output, include_reply, rate_requested = "sticker", False, False
    message_count = 1
    content_tokens = []
    for token in (context.args or []):
        low = token.lower()
        if low == "p": output = "photo"
        elif low == "i": output = "document"
        elif low == "r": include_reply = True
        elif low == "rate": rate_requested = True
        elif low.isdigit():
            if message_count != 1:
                return await msg.reply_text("Ek hi message count do. Example: /q 3")
            message_count = int(low)
        else:
            content_tokens.append(token)

    if message_count < 1 or message_count > 10:
        return await msg.reply_text("Thread quote ke liye 2 se 10 messages select karo. Example: kisi message par reply karke /q 3")
    if message_count > 1 and chat.type not in ("group", "supergroup"):
        return await msg.reply_text("Multi-message /q N abhi group chats mein available hai; private chat mein /q use karo.")
    if (include_reply or message_count > 1) and not replied:
        return await msg.reply_text("Pehle jis message se quote banana hai us par reply karo, phir /q r ya /q 3 bhejo.")

    # Named colours such as /q blue are quote-card backgrounds. Hex text
    # colour remains explicit; use bg:#RRGGBB for a hex background.
    explicit_text_color = bool(content_tokens and re.fullmatch(r"#[0-9a-fA-F]{6}", content_tokens[0]))
    colors, rounded, text, gradient = _color_args(content_tokens)
    if message_count > 1 and text:
        return await msg.reply_text("Message count ke saath custom text mat do. Example: reply karke /q 3 blue bhejo.")
    if not colors:
        colors = [COLORS.get(_setting(context, chat.id, "color", "black"), COLORS["black"])]
    bubble_color = tuple(colors[0]) + (255,) if colors and not gradient and not explicit_text_color else None
    gradient_colors = colors if gradient else None
    text_color = tuple(colors[0]) + (255,) if explicit_text_color and not gradient else None

    target = replied if replied and (not text or include_reply or message_count > 1) else None
    plain_text = text if text else None
    sender_name_override = None

    if message_count > 1 and target:
        connection = _db(context)
        if connection is None:
            return await msg.reply_text("Multi-message quote history abhi unavailable hai. /q se single message quote kar sakte ho.")
        try:
            with connection as c:
                rows = c.execute(
                    "SELECT user_id,sender_name,content FROM quote_message_cache "
                    "WHERE chat_id=? AND message_id<? ORDER BY message_id DESC LIMIT ?",
                    (chat.id, target.message_id, message_count - 1),
                ).fetchall()
            if len(rows) < message_count - 1:
                available = len(rows) + 1
                return await msg.reply_text(
                    f"Is chat mein abhi sirf {available} message(s) ka recent cache available hai. "
                    "Disha ko group mein admin banao ya BotFather mein Group Privacy disable karo; "
                    "cache aage ke messages se build hoga. Purane messages Telegram Bot API se fetch nahi ho sakte."
                )
            thread = list(reversed(rows))
            group_hidden = _setting(context, chat.id, "hidden", "off") == "on"
            for item in thread:
                if group_hidden or (item["user_id"] and _privacy_hidden(context, item["user_id"])):
                    item["sender_name"] = "Anonymous"
            target_user_id = target.from_user.id if target.from_user else None
            target_name = (
                target.from_user.full_name if target.from_user else
                (target.sender_chat.title if target.sender_chat else "Member")
            )
            if group_hidden or (target_user_id and _privacy_hidden(context, target_user_id)):
                target_name = "Anonymous"
            target_text = target.text or target.caption or (
                "[Photo]" if target.photo else "[Sticker]" if target.sticker else
                "[Video]" if target.video or target.animation else "[Media message]"
            )
            thread.append({"sender_name": target_name, "content": target_text})
            plain_text = "\n".join(
                f"{item['sender_name']}: {item['content']}" for item in thread
            )
            sender_name_override = f"Conversation · {message_count} messages"
        except Exception:
            log.exception("Could not retrieve cached quote thread")
            return await msg.reply_text("Recent quote thread load nahi ho paaya. /q se single message try karo.")

    if target is None and not plain_text:
        return await msg.reply_text(
            "DISHA STICKER STUDIO\nReply to a message with /q.\n"
            "Usage: /q | /q color | /q r color — reply to a photo/video/GIF/text message.\n"
            "Use /q r to include the replied message's parent reply preview.\n"
            "Use /q 3 to combine the replied message with the previous 2 cached messages.\n"
            "Flags: p = photo, i = document, rate = rating buttons. Colours: /q blue or /q r blue; gradient: /q gradient red,blue."
        )
    hidden = _setting(context, chat.id, "hidden", "off") == "on"
    try:
        data = await _make_quote_sticker(
            context, target, requester=user, plain_text=plain_text,
            bubble_color=bubble_color, gradient_colors=gradient_colors,
            text_color=text_color, include_reply_preview=include_reply, hide_author=hidden,
            sender_name_override=sender_name_override,
        )
        emoji = _setting(context, chat.id, "emoji", "💬")
        if output == "photo":
            with Image.open(io.BytesIO(data)) as image:
                png = io.BytesIO()
                image.convert("RGBA").save(png, format="PNG", optimize=True)
            return await msg.reply_photo(photo=png.getvalue(), caption="Quote image")
        if output == "document":
            return await msg.reply_document(document=data, filename="quote.webp")
        sent = await _reply_sticker_with_retry(msg, data, emoji)
        # Generated stickers are not stored in the quote database by default.
        # Persistence is opt-in only: /q rate or an admin-enabled /qrate on.
        quote_id = None
        if rate_requested or _setting(context, chat.id, "rating", "off") == "on":
            privacy_user_id = target.from_user.id if target and target.from_user else user.id
            privacy = _privacy_hidden(context, privacy_user_id)
            author_id = None if hidden or privacy else (
                target.from_user.id if target and target.from_user else user.id
            )
            author_name = "Anonymous" if hidden or privacy else (
                sender_name_override or
                (target.from_user.full_name if target and target.from_user else user.full_name)
            )
            quote_text = _clean_quote_text(plain_text if plain_text is not None else
                                           ((target.text or target.caption or "") if target else ""))
            try:
                quote_id = _save_quote(
                    context, chat.id, target.message_id if target else msg.message_id,
                    author_id, author_name, quote_text, sent.sticker.file_id,
                )
            except Exception:
                log.exception("Could not persist explicitly requested quote")
            if quote_id:
                try:
                    await sent.edit_reply_markup(reply_markup=_rating_keyboard(quote_id))
                except Exception:
                    log.exception("Could not attach quote rating buttons")
        await msg.reply_text("Quote sticker ready. Pack mein save karne ke liye is sticker par reply karke /own bhejo.")
    except MissingGlyphError as exc:
        log.warning("Quote contains an unsupported glyph: %s", exc)
        await msg.reply_text("Is text ka ek ya zyada character available fonts mein nahi mila. English, Hindi aur bundled emoji try karo.")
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
            [InlineKeyboardButton("💬 Quote Maker", callback_data="sticker:quote"),
             InlineKeyboardButton("🎨 Settings", callback_data="sticker:settings")],
            [InlineKeyboardButton("📦 My Pack", callback_data="sticker:pack"),
             InlineKeyboardButton("🔎 Saved Quotes", callback_data="sticker:search")],
        ])
    return InlineKeyboardMarkup([[InlineKeyboardButton("‹ Back to Studio", callback_data="sticker:home")]])


async def sticker_menu_callback(update, context):
    query = update.callback_query
    section = query.data.split(":", 1)[1]
    panels = {
        "home": (
            "✦ <b>DISHA STICKER STUDIO</b> ✦\n"
            "Turn messages and photos into clean, compact stickers.\n\n"
            "<b>Choose a section below.</b>"
        ),
        "quote": (
            "💬 <b>QUOTE MAKER</b>\n"
            "<code>Reply → /q</code> — create a compact quote sticker\n"
            "<code>/q Your text</code> — make a text quote\n"
            "<code>/q red Your text</code> — solid colour\n"
            "<code>/q gradient blue,pink Your text</code> — gradient\n"
            "<code>/q p</code> — image · <code>/q i</code> — WebP file\n"
            "<code>/q r</code> — include @username with the quote · <code>/q rate</code> — rating buttons"
        ),
        "settings": (
            "🎨 <b>STUDIO SETTINGS</b>\n"
            "<code>/qcolor blue</code> — default group colour\n"
            "<code>/qemoji ✨</code> — sticker emoji\n"
            "<code>/qb</code> — view bundled emoji artwork\n"
            "<code>/qrate on|off</code> — group quote ratings\n"
            "<code>/privacy</code> — hide your identity\n"
            "<code>/hidden</code> — anonymize all new group quotes"
        ),
        "pack": (
            "📦 <b>PERSONAL STICKER PACK</b>\n"
            "<code>/sticker</code> — convert a replied photo\n"
            "<code>/own</code> or <code>/kang</code> — save a replied sticker\n"
            "<code>/pack</code> — open your personal pack\n"
            "<code>/delsticker</code> — remove a sticker\n"
            "<code>/qs</code> add · <code>/qd</code> delete"
        ),
        "search": (
            "🔎 <b>SAVED QUOTES</b>\n"
            "<code>/qtop</code> — top-rated quotes\n"
            "<code>/qrand</code> — random saved quote\n"
            "<code>/qfind words</code> — search this chat\n"
            "<code>/q_ID</code> — recall a saved quote\n\n"
            "Quotes are stored per chat. Rating buttons appear when enabled."
        ),
    }
    if section not in panels:
        section = "home"
    text = panels[section]
    await query.answer()
    await query.edit_message_text(
        text, parse_mode="HTML", reply_markup=_sticker_menu_keyboard(section)
    )


async def sticker_help(update, context):
    await update.effective_message.reply_text(
        "✦ <b>DISHA STICKER STUDIO</b> ✦\n"
        "A compact quote and personal sticker-pack toolkit.\n\n"
        "<b>Quote shortcuts</b>\n"
        "• Reply + /q — make a quote sticker\n"
        "• Reply + /q r — include the parent reply\n"
        "• Reply + /q 3 — combine 3 recent group messages\n"
        "• /q #ff6688 — text colour; /q bg:#ff6688 — card background\n"
        "• /q gradient #ff6688,#3344ff — gradient background\n\n"
        "<b>Choose what you want to do.</b>",
        parse_mode="HTML",
        reply_markup=_sticker_menu_keyboard(),
        disable_web_page_preview=True,
    )


def is_private_stickerpack_start(args, chat_type):
    """Recognize only the private-chat deep link used for first-time pack setup."""
    return bool(args and args[0] == "stickerpack" and chat_type == "private")


def register_sticker_studio_handlers(application):
    """Register Sticker Studio creation, packs, settings, search and ratings."""
    handlers = {
        "q": q_command, "sticker": sticker_command, "kang": kang_command,
        "own": kang_command, "addsticker": kang_command, "qs": kang_command,
        "pack": pack_command, "delsticker": delsticker_command, "qd": delsticker_command,
        "stickerhelp": sticker_help, "qcolor": qcolor_command, "qemoji": qemoji_command,
        "qb": qb_command, "qrate": qrate_command, "qtop": qtop_command,
        "qrand": qrand_command, "qfind": qfind_command,
        "privacy": privacy_command, "hidden": hidden_command,
    }
    for name, callback in handlers.items():
        application.add_handler(CommandHandler(name, callback))
    application.add_handler(CallbackQueryHandler(quote_rating_callback, pattern=r"^qrate:"))
    application.add_handler(CallbackQueryHandler(sticker_menu_callback, pattern=r"^sticker:"))
    application.add_handler(MessageHandler(
        filters.COMMAND & filters.Regex(r"^/q_[a-f0-9]{10}(?:@\w+)?$"), quote_by_id
    ))
