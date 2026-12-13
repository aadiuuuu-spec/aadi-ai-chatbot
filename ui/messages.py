"""Telegram-facing Sticker Studio message templates."""
from html import escape


def saved_pack(count, url):
    return (
        "✦ <b>STICKER SAVED</b>\n"
        f"Your personal pack now has <b>{int(count)}</b> stickers.\n"
        f'<a href="{escape(url, quote=True)}">OPEN STICKER PACK</a>'
    )


def pack_empty():
    return (
        "✦ <b>YOUR STICKER PACK</b>\n"
        "Your personal pack is not created yet.\n"
        "Reply to a static sticker and use /own to add it."
    )


def pack_unavailable():
    return (
        "⚠️ <b>PACK TEMPORARILY UNAVAILABLE</b>\n"
        "Telegram could not load your pack right now. Try again shortly."
    )


def needs_private_start(url):
    return (
        "✦ <b>ONE-TIME SETUP REQUIRED</b>\n"
        "Open Disha in a private chat using the button below, press START, "
        "then retry the sticker command."
    ), url


def sticker_added(count, url):
    return saved_pack(count, url)


def sticker_removed():
    return "✦ <b>STICKER REMOVED</b>\nThe sticker was removed from your personal pack."


def sticker_not_owned():
    return "⚠️ This sticker does not belong to your personal Disha pack."


def sticker_usage():
    return (
        "✦ <b>STICKER STUDIO</b>\n"
        "<code>/q Your text</code> — dark quote bubble\n"
        "<code>/q red Your text</code> — solid color bubble\n"
        "<code>/q gradient blue,pink Your text</code> — explicit gradient\n"
        "Reply to a message with <code>/q</code> or <code>/q r</code> to quote it."
    )


def sticker_conversion_error():
    return "⚠️ Could not convert this photo. Try a regular photo under the processing limit."


def generic_telegram_error(action):
    return f"⚠️ Telegram could not {escape(action)} right now. Please retry shortly."
