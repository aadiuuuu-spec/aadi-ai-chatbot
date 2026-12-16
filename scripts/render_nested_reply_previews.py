"""Generate deterministic nested-reply previews across the supported solid colors."""
from pathlib import Path

from sticker_studio import COLORS, _quote_png_bytes
from ui.render import render_quote_sticker

OUT = Path("artifacts")
OUT.mkdir(parents=True, exist_ok=True)

# Pink is intentionally first so its fresh render is easy to locate.
colors = ("pink", "white", "yellow", "black", "blue")
for color_name in colors:
    webp = render_quote_sticker(
        "Here's the reply to the original message.",
        sender_name="Sam",
        reply_preview="Aditya Kumar: The original parent message.",
        bubble_color=COLORS[color_name],
    )
    filename = f"q-r-{color_name}.png"
    (OUT / filename).write_bytes(_quote_png_bytes(webp))
    print(f"generated {OUT / filename}")
