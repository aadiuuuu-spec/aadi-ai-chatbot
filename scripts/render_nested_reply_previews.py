"""Generate deterministic PNG examples for database-backed nested quote previews."""
from pathlib import Path

from sticker_studio import _quote_png_bytes
from ui.render import render_quote_sticker

OUT = Path("artifacts")
OUT.mkdir(parents=True, exist_ok=True)

examples = {
    "nested-reply-normal.png": {
        "text": "This is the message being quoted.",
        "sender": "Aditya Kumar",
        "preview": None,
    },
    "nested-reply-q-r.png": {
        "text": "Here's the reply to the original message.",
        "sender": "Sam",
        "preview": "Aditya Kumar: The original parent message.",
    },
    "nested-reply-qr.png": {
        "text": "A reply quoted with the /qr shortcut.",
        "sender": "Sam",
        "preview": "Aditya Kumar: The original parent message.",
    },
}

for filename, item in examples.items():
    webp = render_quote_sticker(
        item["text"], item["sender"], reply_preview=item["preview"],
    )
    (OUT / filename).write_bytes(_quote_png_bytes(webp))
    print(f"generated {OUT / filename}")
