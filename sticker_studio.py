"""Disha Sticker Studio: quick text stickers, photo conversion and personal packs."""
import io
import re
import logging
from PIL import Image, ImageDraw, ImageFont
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


async def q_command(update, context):
    msg, user = update.effective_message, update.effective_user
    if not msg or not user: return
    colors, rounded, text = _color_args(context.args or [])
    replied = msg.reply_to_message
    if replied and replied.photo and not text:
        try:
            data = await _photo_to_webp(context, replied.photo[-1], rounded)
            sent = await msg.reply_sticker(data, emoji="✨")
            saved = await _save_to_personal_pack(context, user, sent.sticker)
            if saved:
                await msg.reply_text(f"✅ Sticker saved to your Static pack #{saved['count']}\\n⚡ It may take a few minutes to appear: {saved['url']}", disable_web_page_preview=True)
            else: await msg.reply_text("Sticker ban gaya! Auto-save fail hua. Is sticker par reply karke /own bhejo.")
        except Exception:
            log.exception("Reply-photo quick sticker failed")
            await msg.reply_text("Photo sticker nahi ban paaya. Ek normal photo try karo.")
        return
    if not text and replied: text = replied.text or replied.caption or ""
    if not text:
        return await msg.reply_text("🎨 <b>QUICK STICKER</b>\\n<code>/q Hello</code> — gradient\\n<code>/q r Hello</code> — rounded\\n<code>/q red Hello</code> — colour\\nReply /q to a photo to make a photo sticker.\\nGenerated stickers auto-save to your Static pack.", parse_mode="HTML")
    try:
        data = render_text_sticker(text, colors, rounded)
        sent = await msg.reply_sticker(data, emoji="✨")
        saved = await _save_to_personal_pack(context, user, sent.sticker)
        if saved:
            await msg.reply_text(f"✅ Sticker saved to your Static pack #{saved['count']}\\n⚡ It may take a few minutes to appear: {saved['url']}", disable_web_page_preview=True)
        else: await msg.reply_text("Sticker ban gaya! Auto-save fail hua. Is sticker par reply karke /own bhejo.")
    except Exception:
        log.exception("Quick sticker generation failed")
        await msg.reply_text("Sticker create nahi ho paaya. Thoda chhota text try karo.")


async def _source_sticker(msg):
    if msg.reply_to_message and msg.reply_to_message.photo: return msg.reply_to_message.photo[-1]
    if msg.photo: return msg.photo[-1]
    return None


async def _photo_to_webp(context, source, rounded=False):
    file = await context.bot.get_file(source.file_id)
    raw = await file.download_as_bytearray()
    im = Image.open(io.BytesIO(raw)).convert("RGBA")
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
        if saved: await msg.reply_text(f"✅ Sticker saved to your Static pack #{saved['count']}\\n{saved['url']}", disable_web_page_preview=True)
        else: await msg.reply_text("Sticker ban gaya, lekin auto-save nahi hua. Sticker par reply karke /own bhejo.")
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
    except Exception:
        log.exception("Could not save sticker to personal pack")
        return None


async def kang_command(update, context):
    msg, user = update.effective_message, update.effective_user
    src = msg.reply_to_message.sticker if msg.reply_to_message else None
    if not src: return await msg.reply_text("Jis sticker ko save karna hai us par reply karke /own bhejo.")
    saved = await _save_to_personal_pack(context, user, src)
    if saved: await msg.reply_text(f"✅ Sticker saved to your Static pack #{saved['count']}\\n{saved['url']}", disable_web_page_preview=True)
    else: await msg.reply_text("Pack update nahi ho paaya. Abhi static stickers hi supported hain; phir retry karo.")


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
        "<b>QUICK TEXT STICKERS</b>\n"
        "<code>/q Hello</code> — stylish gradient sticker\n"
        "<code>/q r Hello</code> — rounded sticker design\n"
        "<code>/q red Hello</code> — red background\n"
        "<code>/q blue Hello</code> — blue background\n"
        "<code>/q green Hello</code> — green background\n"
        "<code>/q pink Hello</code> — pink background\n"
        "<code>/q purple Hello</code> — purple background\n"
        "<code>/q black Hello</code> — black background\n"
        "<code>/q white Hello</code> — white background\n"
        "<code>/q yellow Hello</code> — yellow background\n"
        "<code>/q orange Hello</code> — orange background\n"
        "<code>/q cyan Hello</code> — cyan background\n"
        "<code>/q red,blue,green Hello</code> — multi-colour gradient\n"
        "<code>/q</code> — reply to a text message to turn it into a sticker\n\n"
        "<b>PHOTO STICKERS</b>\n"
        "<code>/sticker</code> — reply to a photo to convert it into a sticker\n\n"
        "<b>STICKER PACKS</b>\n"
        "<code>/own</code>, <code>/kang</code> or <code>/addsticker</code> — reply to any static sticker to save it in your personal pack\n"
        "<code>/pack</code> — open your personal pack link\n"
        "<code>/delsticker</code> — reply to a sticker in your pack to remove it\n\n"
        "<b>TIP</b>\n"
        "Generated /q and /sticker results auto-save to your personal Static pack. You can also reply to any static sticker with /own. Animated/video stickers are not supported in personal packs yet.",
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
                existing + [item for item in additions if item.command not in known],
                scope=scope,
            )
    except Exception:
        log.exception("Could not publish Sticker Studio commands")
