#!/usr/bin/env python3
"""Vendor a curated 64px Twemoji PNG set into assets/emoji.

Run manually before committing: python scripts/vendor_twemoji.py
Source is pinned to jdecked/twemoji v17.0.2. This is a build-time utility;
the bot renderer never downloads emoji at runtime.
"""
from __future__ import annotations

import io
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "assets" / "emoji"
VERSION = "v17.0.2"
BASE = f"https://cdn.jsdelivr.net/gh/jdecked/twemoji@{VERSION}/assets/72x72"

EMOJIS = """
😀 😃 😄 😁 😆 😅 😂 🙂 🙃 😉 😊 😇 🥰 😍 🤩 😘 😗 ☺️ 😚 😙 🥲 😋 😛 😜 🤪 😝 🤑 🤗 🤭 🫢 🫣 🤫 🤔 🫡 🤐 🤨 😐 😑 😶 🫥 😏 😒 🙄 😬 🤥 😌 😔 😪 🤤 😴 😷 🤒 🤕 🤢 🤮 🤧 🥵 🥶 🥴 😵 🤯 🤠 🥳 🥸 😎 🤓 🧐 😕 🫤 😟 🙁 ☹️ 😮 😯 😲 😳 🥺 🥹 😦 😧 😨 😰 😥 😢 😭 😱 😖 😣 😞 😓 😩 😫 🥱 😤 😡 😠 🤬 😈 👿 💀 ☠️ 💩 🤡 👻 👽 👾 🤖 🎃 😺 😸 😹 😻 😼 😽 🙀 😿 😾
👋 🤚 🖐️ ✋ 🖖 🫱 🫲 🫳 🫴 👌 🤌 🤏 ✌️ 🤞 🫰 🤟 🤘 🤙 👈 👉 👆 🖕 👇 ☝️ 🫵 👍 👎 ✊ 👊 🤛 🤜 👏 🙌 🫶 👐 🤲 🙏 ✍️ 💅 🤳 💪 🦾 🦿 🦵 🦶 👂 🦻 👃
❤️ 🧡 💛 💚 💙 💜 🖤 🤍 🤎 💔 ❤️‍🔥 ❤️‍🩹 💖 💗 💓 💞 💕 💘 💝 💟 ❣️ 💌 💋 💯 💢 💥 💫 💦 💨 🕳️ 💬 🗨️ 🗯️ 💭 💤
🐶 🐱 🐭 🐹 🐰 🦊 🐻 🐼 🐻‍❄️ 🐨 🐯 🦁 🐮 🐷 🐸 🐵 🙈 🙉 🙊 🐔 🐧 🐦 🐤 🦆 🦉 🦇 🐺 🐗 🐴 🦄 🐝 🪱 🦋 🐌 🐞 🐜 🪰 🪲 🪳 🦟 🦗 🕷️ 🦂 🐢 🐍 🦎 🦖 🦕 🐙 🦑 🦐 🦀 🐠 🐟 🐬 🐳 🦈 🐊 🐅 🐆 🦓 🦍 🦧 🐘 🦛 🦏 🐪 🦒 🦘 🦬 🐃 🐂 🐄 🐎 🐖 🐏 🐑 🦙 🐐 🦌 🐕 🦮 🐈 🐓 🦃 🦚 🦜 🦢 🦩 🕊️ 🐇 🦝 🦨 🦡 🦫 🦦 🦥 🐁 🐀 🐿️ 🦔
🌸 💐 🌷 🌹 🥀 🌺 🌻 🌼 🌵 🌲 🌳 🌴 🌱 🌿 ☘️ 🍀 🍁 🍂 🍃 🍄 🌾 💮 🪷
🍇 🍈 🍉 🍊 🍋 🍌 🍍 🥭 🍎 🍏 🍐 🍑 🍒 🍓 🫐 🥝 🍅 🫒 🥥 🥑 🍆 🥔 🥕 🌽 🌶️ 🫑 🥒 🥬 🥦 🧄 🧅 🍄 🥜 🌰 🍞 🥐 🥖 🫓 🥨 🥯 🥞 🧇 🧀 🍖 🍗 🥩 🥓 🍔 🍟 🍕 🌭 🥪 🌮 🌯 🫔 🥙 🧆 🥚 🍳 🥘 🍲 🥣 🥗 🍿 🧈 🧂 🥫 🍱 🍘 🍙 🍚 🍛 🍜 🍝 🍠 🍢 🍣 🍤 🍥 🥮 🍡 🥟 🥠 🥡 🦪 🍦 🍧 🍨 🍩 🍪 🎂 🍰 🧁 🥧 🍫 🍬 🍭 🍮 🍯 🍼 🥛 ☕ 🫖 🍵 🧃 🥤 🧋 🍶 🍺 🍻 🥂 🍷 🥃 🍸 🍹 🧉
⚽ 🏀 🏈 ⚾ 🥎 🎾 🏐 🏉 🎱 🏓 🏸 🏒 🏑 🥍 🏏 🥅 ⛳ 🏹 🎣 🤿 🥊 🥋 🎽 🛹 🛼 🛷 ⛸️ 🥌 🎿 ⛷️ 🏂 🏋️ 🤼 🤸 ⛹️ 🤺 🏌️ 🏇 🧘 🏄 🏊 🤽 🚴 🚵
🎮 🕹️ 🎲 ♟️ 🧩 🧸 🪁 🎯 🎳 🎰 🎨 🎭 🎪 🎤 🎧 🎼 🎹 🥁 🎷 🎺 🎸 🪕 🎻
🚗 🚕 🚙 🚌 🚎 🏎️ 🚓 🚑 🚒 🚐 🛻 🚚 🚛 🚜 🛵 🏍️ 🚲 🛴 🚨 🚔 🚍 🚘 🚖 🚡 🚠 🚟 🚃 🚋 🚞 🚝 🚄 🚅 🚈 🚂 ✈️ 🛫 🛬 🚀 🛸 🚁 ⛵ 🚤 🛥️ 🚢 ⚓
🌍 🌎 🌏 🌕 🌖 🌗 🌘 🌑 🌒 🌓 🌔 🌙 ⭐ 🌟 ✨ ⚡ ☄️ 💧 ☔ ⛄ ❄️ 🌈 🔥 🌪️ 🌊
⌚ 📱 💻 ⌨️ 🖥️ 🖨️ 🖱️ 🖲️ 💽 💾 💿 📀 📷 📸 📹 🎥 📺 📻 🎙️ ⏰ ⌛ ⏳ 🔋 🔌 💡 🔦 🕯️ 🧯 🛒 🎁 🎈 🎉 🎊 🎀 🏆 🥇 🥈 🥉 🏅 🎖️ 🔔 🔕 📣 📢 🔑 🗝️ 🔒 🔓 🔏 🔐
☀️ ☁️ 🌤️ ⛅ 🌥️ 🌦️ 🌧️ ⛈️ 🌩️ 🌨️ 🌫️ 🌬️ 🌡️
😀 😁 😍 🥰 😎 😂 😭 🤔 🙄 😴 🥳 🤩 🥺 😤 😡 🤯 🤗 😇 🫶 👍 👎 👏 🙏 💪 👋 🤝 🫂
🇮🇳 🇺🇸 🇬🇧 🇯🇵 🇰🇷 🇨🇦 🇦🇺 🇫🇷 🇩🇪 🇮🇹 🇪🇸 🇧🇷 🇷🇺 🇨🇳 🇵🇰 🇳🇵 🇧🇩 🇱🇰 🇦🇪 🇸🇦 🇿🇦 🇳🇿
👨‍👩‍👧‍👦 👩‍👩‍👧‍👦 👨‍👨‍👧‍👦 👩‍❤️‍👨 👨‍❤️‍👨 👩‍❤️‍👩 👨‍👩‍👦 👩‍👧‍👦 👨‍👧‍👦 👩‍🚀 👨‍🚀 👩‍💻 👨‍💻 👩‍🎓 👨‍🎓 👩‍🍳 👨‍🍳 👩‍🎤 👨‍🎤 👩‍🎨 👨‍🎨 👩‍🏫 👨‍🏫 👩‍⚕️ 👨‍⚕️ 👩‍🔬 👨‍🔬 👩‍🔧 👨‍🔧 👩‍🚒 👨‍🚒 👩‍✈️ 👨‍✈️ 👩‍⚖️ 👨‍⚖️ 👩‍🌾 👨‍🌾 👩‍🏭 👨‍🏭 👩‍💼 👨‍💼 👩‍🔬 👨‍🔬 👩‍🦰 👨‍🦰 👩‍🦱 👨‍🦱 👩‍🦳 👨‍🦳 👩‍🦲 👨‍🦲
👍🏻 👍🏼 👍🏽 👍🏾 👍🏿 👎🏻 👎🏼 👎🏽 👎🏾 👎🏿 👋🏻 👋🏼 👋🏽 👋🏾 👋🏿 🙏🏻 🙏🏼 🙏🏽 🙏🏾 🙏🏿 💪🏻 💪🏼 💪🏽 💪🏾 💪🏿 👏🏻 👏🏼 👏🏽 👏🏾 👏🏿
""".split()

def filename(emoji: str) -> str:
    points = [f"{ord(ch):x}" for ch in emoji if ord(ch) not in (0xFE0E, 0xFE0F)]
    return "-".join(points) + ".png"

PRIORITY_EMOJIS = """
🇮🇳 🇺🇸 🇬🇧 🇯🇵 🇰🇷 🇨🇦 🇦🇺 🇫🇷 🇩🇪 🇮🇹 🇪🇸 🇧🇷 🇷🇺 🇨🇳 🇵🇰 🇳🇵 🇧🇩 🇱🇰 🇦🇪 🇸🇦 🇿🇦 🇳🇿
👨‍👩‍👧‍👦 👩‍👩‍👧‍👦 👨‍👨‍👧‍👦 👩‍❤️‍👨 👨‍❤️‍👨 👩‍❤️‍👩 👨‍👩‍👦 👩‍👧‍👦 👨‍👧‍👦
👍🏻 👍🏼 👍🏽 👍🏾 👍🏿 👎🏻 👎🏼 👎🏽 👎🏾 👎🏿 👋🏻 👋🏼 👋🏽 👋🏾 👋🏿 🙏🏻 🙏🏼 🙏🏽 🙏🏾 🙏🏿 💪🏻 💪🏼 💪🏽 💪🏾 💪🏿
""".split()


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    unique = list(dict.fromkeys(PRIORITY_EMOJIS + EMOJIS))[:250]
    if len(unique) != 250:
        raise SystemExit(f"Expected 250 unique emoji; got {len(unique)}")
    total = 0
    failed = []
    for index, emoji in enumerate(unique, 1):
        name = filename(emoji)
        target = OUT / name
        if not target.exists():
            url = f"{BASE}/{name}"
            try:
                request = urllib.request.Request(url, headers={"User-Agent": "Disha-Sticker-Studio/1.0"})
                with urllib.request.urlopen(request, timeout=20) as response:
                    raw = response.read(512 * 1024 + 1)
                if len(raw) > 512 * 1024:
                    raise ValueError("source PNG too large")
                with Image.open(io.BytesIO(raw)) as source:
                    source.load()
                    if source.format != "PNG":
                        raise ValueError("source is not PNG")
                    tile = source.convert("RGBA").resize((64, 64), Image.Resampling.LANCZOS)
                    tile.save(target, "PNG", optimize=True)
            except Exception as exc:
                failed.append((emoji, name, str(exc)))
                continue
        total += target.stat().st_size
        print(f"[{index}/{len(unique)}] {name} ({target.stat().st_size} bytes)")
        time.sleep(0.02)
    if failed:
        print("\nMissing/failed source assets:", file=sys.stderr)
        for emoji, name, error in failed:
            print(f"{emoji} {name}: {error}", file=sys.stderr)
        return 1
    print(f"\nTwemoji {VERSION}: {len(unique)} PNGs, {total:,} bytes ({total / 1_000_000:.2f} MB, {total / 1_048_576:.2f} MiB)")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
