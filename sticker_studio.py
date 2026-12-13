"""Disha Sticker Studio: quick text stickers, photo conversion and personal packs."""
import io
import re
import logging
from PIL import Image, ImageDraw, ImageFont, ImageOps
from telegram import (\n    InputSticker, BotCommand, BotCommandScopeDefault,\n    BotCommandScopeAllPrivateChats, BotCommandScopeAllGroupChats,\n)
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
    """Create a compact Baka-inspired quote card: identity header + inset message bubble."""
    text = (text or "").strip() or "Shared a media message"
    text = text[:600]
    sender_name = (sender_name or "Telegram User").strip()[:48]

    canvas_size = 512
    card_width = 390
    avatar_size = 44
    body_font_size = 18
    body_font = _font(body_font_size)
    name_font = _font(18)
    label_font = _font(11)

    outer = Image.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))
    measure = ImageDraw.Draw(outer)
    inner_width = card_width - 64

    lines = []
    for paragraph in text.splitlines() or [text]:
        lines.extend(_wrap(measure, paragraph, body_font, inner_width) or [""])
    line_heights = [
        measure.textbbox((0, 0), line or " ", font=body_font)[3]
        - measure.textbbox((0, 0), line or " ", font=body_font)[1]
        for line in lines
    ]
    line_gap = 6
    max_lines = 9
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        last = lines[-1].rstrip(" .")
        while last and measure.textbbox((0, 0), last + "…", font=body_font)[2] > inner_width:
            last = last[:-1]
        lines[-1] = (last or "…") + "…"
        line_heights = [
            measure.textbbox((0, 0), line or " ", font=body_font)[3]
            - measure.textbbox((0, 0), line or " ", font=body_font)[1]
            for line in lines
        ]

    body_height = sum(line_heights) + max(0, len(lines) - 1) * line_gap
    bubble_padding_y = 15
    bubble_height = body_height + bubble_padding_y * 2
    header_height = 76
    card_height = max(164, header_height + bubble_height + 22)
    card_height = min(card_height, 410)
    card_left = (canvas_size - card_width) // 2
    card_top = (canvas_size - card_height) // 2

    # Restrained charcoal surface, fine outline and a separate inset message surface.
    draw = ImageDraw.Draw(outer)
    card_box = (card_left, card_top, card_left + card_width, card_top + card_height)
    draw.rounded_rectangle(card_box, radius=27, fill=(20, 23, 32, 255),
                           outline=(57, 62, 77, 255), width=2)

    avatar = None
    if avatar_bytes:
        try:
            avatar = Image.open(io.BytesIO(avatar_bytes)).convert("RGBA")
            avatar = ImageOps.fit(
                avatar, (avatar_size, avatar_size), method=Image.Resampling.LANCZOS
            )
        except Exception:
            log.info("Quote avatar decode failed; using initials", exc_info=True)

    if avatar is None:
        avatar = Image.new("RGBA", (avatar_size, avatar_size), (75, 83, 111, 255))
        ad = ImageDraw.Draw(avatar)
        initial = (sender_name[:1] or "?").upper()
        initial_font = _font(23)
        initial_box = ad.textbbox((0, 0), initial, font=initial_font)
        ad.text(
            ((avatar_size - (initial_box[2] - initial_box[0])) / 2 - initial_box[0],
             (avatar_size - (initial_box[3] - initial_box[1])) / 2 - initial_box[1]),
            initial, font=initial_font, fill=(248, 249, 252, 255)
        )

    avatar_mask = Image.new("L", (avatar_size, avatar_size), 0)
    ImageDraw.Draw(avatar_mask).ellipse((0, 0, avatar_size - 1, avatar_size - 1), fill=255)
    avatar.putalpha(avatar_mask)
    outer.alpha_composite(avatar, (card_left + 19, card_top + 16))

    text_draw = ImageDraw.Draw(outer)
    name_size = 18
    while name_size > 13:
        name_font = _font(name_size)
        if text_draw.textbbox((0, 0), sender_name, font=name_font)[2] <= card_width - 104:
            break
        name_size -= 1
    name_box = text_draw.textbbox((0, 0), sender_name, font=name_font)
    text_draw.text(
        (card_left + 76, card_top + 19 - name_box[1]),
        sender_name, font=name_font, fill=(244, 246, 250, 255)
    )
    text_draw.text(
        (card_left + 77, card_top + 44),
        "QUOTED MESSAGE", font=label_font, fill=(151, 158, 178, 255)
    )

    bubble_left = card_left + 16
    bubble_top = card_top + header_height
    bubble_right = card_left + card_width - 16
    bubble_bottom = bubble_top + bubble_height
    text_draw.rounded_rectangle(
        (bubble_left, bubble_top, bubble_right, bubble_bottom),
        radius=17, fill=(31, 35, 47, 255)
    )
    text_draw.rounded_rectangle(
        (bubble_left + 11, bubble_top + 13, bubble_left + 14, bubble_bottom - 13),
        radius=2, fill=(133, 121, 235, 255)
    )

    y = bubble_top + bubble_padding_y
    for line, line_height in zip(lines, line_heights):
        box = text_draw.textbbox((0, 0), line or " ", font=body_font)
        text_draw.text(
            (bubble_left + 25, y - box[1]),
            line, font=body_font, fill=(231, 234, 241, 255)
        )
        y += line_height + line_gap

    output = io.BytesIO()
    outer.save(output, "WEBP", quality=92, method=6)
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
                "💬 <b>QUOTE STICKER</b>\n"
                "Jis user ka quote sticker banana hai, uske message par reply karke <code>/q r</code> bhejo.\n"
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
                    _pack_success_text(saved),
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
                    _pack_success_text(saved),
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
            "🎨 <b>DISHA QUICK STICKERS</b>\n"
            "<code>/q Hello</code> — gradient text sticker\n"
            "<code>/q r</code> — replied user ka avatar + name + message quote sticker\n"
            "<code>/q red Hello</code> — colour style\n"
            "Photo par <code>/q</code> reply — photo sticker\n"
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
                _pack_success_text(saved),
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
            await msg.reply_text(_pack_success_text(saved), disable_web_page_preview=True)
        else:
            await msg.reply_text("Sticker ban gaya, lekin pack save nahi hua. Disha PM mein /start karke /own retry karo.")
    except Exception:
        log.exception("Photo-to-sticker conversion failed")
        await msg.reply_text("Is media ko sticker mein convert nahi kar paayi. Ek normal photo try karo.")


def _pack_name(user_id, bot_username):
    suffix = re.sub(r"[^A-Za-z0-9_]", "", (bot_username or "DishaBot").lstrip("@")) or "DishaBot"
    prefix = f"Disha_{user_id}"
    return f"{prefix}_by_{suffix}"[:64]


def _pack_success_text(saved):
    """Report whether a pack was created or an existing pack was updated."""
    if saved.get("created"):
        return (
            "✨ New Static pack #1 created & sticker saved!\n"
            "⚡️ It can take 2-3 mins to reflect.\n"
            f"{saved['url']}"
        )
    return (
        "✨ Sticker saved to your Static pack!\n"
        f"📦 {saved['count']} stickers in your pack.\n"
        f"{saved['url']}"
    )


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
            return {"count": len(pack.stickers), "url": f"https://t.me/addstickers/{name}", "created": True}
        await context.bot.add_sticker_to_set(user_id=user.id, name=name, sticker=item)
        pack = await context.bot.get_sticker_set(name)
        return {"count": len(pack.stickers), "url": f"https://t.me/addstickers/{name}", "created": False}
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
        await msg.reply_text(_pack_success_text(saved), disable_web_page_preview=True)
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
