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
    """Return the renderer's canonical filename (variation selectors omitted)."""
    points = [f"{ord(ch):x}" for ch in emoji if ord(ch) not in (0xFE0E, 0xFE0F)]
    return "-".join(points) + ".png"


def source_filenames(emoji: str) -> list[str]:
    """Try Twemoji's exact sequence first, then its variation-selector-free form."""
    exact = "-".join(f"{ord(ch):x}" for ch in emoji if ord(ch) != 0xFE0E) + ".png"
    canonical = filename(emoji)
    return list(dict.fromkeys((exact, canonical)))

FONT_URL = "https://raw.githubusercontent.com/notofonts/noto-fonts/main/hinted/ttf/NotoSans/NotoSans-Regular.ttf"
FONT_OUT = ROOT / "assets" / "fonts" / "NotoSans-Regular.ttf"
DEVANAGARI_FONT_URL = "https://raw.githubusercontent.com/notofonts/noto-fonts/main/hinted/ttf/NotoSansDevanagari/NotoSansDevanagari-Regular.ttf"
DEVANAGARI_FONT_OUT = ROOT / "assets" / "fonts" / "NotoSansDevanagari-Regular.ttf"


def _download_devanagari_font() -> None:
    DEVANAGARI_FONT_OUT.parent.mkdir(parents=True, exist_ok=True)
    if DEVANAGARI_FONT_OUT.exists() and DEVANAGARI_FONT_OUT.stat().st_size > 100_000:
        return
    request = urllib.request.Request(
        DEVANAGARI_FONT_URL, headers={"User-Agent": "Disha-Sticker-Studio/1.0"}
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        raw = response.read(2 * 1024 * 1024 + 1)
    if len(raw) > 2 * 1024 * 1024 or len(raw) < 100_000:
        raise ValueError("Downloaded Noto Sans Devanagari font has an unexpected size")
    if raw[:4] not in (b"\x00\x01\x00\x00", b"OTTO"):
        raise ValueError("Downloaded Devanagari file is not a valid TTF/OTF font")
    DEVANAGARI_FONT_OUT.write_bytes(raw)
    print(f"Bundled Noto Sans Devanagari ({len(raw):,} bytes)")


def _download_font() -> None:
    FONT_OUT.parent.mkdir(parents=True, exist_ok=True)
    if FONT_OUT.exists() and FONT_OUT.stat().st_size > 100_000:
        return
    request = urllib.request.Request(
        FONT_URL, headers={"User-Agent": "Disha-Sticker-Studio/1.0"}
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        raw = response.read(2 * 1024 * 1024 + 1)
    if len(raw) > 2 * 1024 * 1024 or len(raw) < 100_000:
        raise ValueError("Downloaded Noto Sans font has an unexpected size")
    if raw[:4] not in (b"\x00\x01\x00\x00", b"OTTO"):
        raise ValueError("Downloaded Noto Sans file is not a valid TTF/OTF font")
    FONT_OUT.write_bytes(raw)
    print(f"Bundled Noto Sans Regular ({len(raw):,} bytes)")


PRIORITY_EMOJIS = """
🇮🇳 🇺🇸 🇬🇧 🇯🇵 🇰🇷 🇨🇦 🇦🇺 🇫🇷 🇩🇪 🇮🇹 🇪🇸 🇧🇷 🇷🇺 🇨🇳 🇵🇰 🇳🇵 🇧🇩 🇱🇰 🇦🇪 🇸🇦 🇿🇦 🇳🇿
👨‍👩‍👧‍👦 👩‍👩‍👧‍👦 👨‍👨‍👧‍👦 👩‍❤️‍👨 👨‍❤️‍👨 👩‍❤️‍👩 👨‍👩‍👦 👩‍👧‍👦 👨‍👧‍👦
👍🏻 👍🏼 👍🏽 👍🏾 👍🏿 👎🏻 👎🏼 👎🏽 👎🏾 👎🏿 👋🏻 👋🏼 👋🏽 👋🏾 👋🏿 🙏🏻 🙏🏼 🙏🏽 🙏🏾 🙏🏿 💪🏻 💪🏼 💪🏽 💪🏾 💪🏿
""".split()


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    _download_font()
    _download_devanagari_font()
    unique = list(dict.fromkeys(PRIORITY_EMOJIS + EMOJIS))
    if len(unique) < 700:
        raise SystemExit(f"Emoji manifest unexpectedly incomplete: only {len(unique)} unique entries")
    total = 0
    failed = []
    for index, emoji in enumerate(unique, 1):
        name = filename(emoji)
        target = OUT / name
        if not target.exists():
            errors = []
            raw = None
            for source_name in source_filenames(emoji):
                url = f"{BASE}/{source_name}"
                try:
                    request = urllib.request.Request(
                        url, headers={"User-Agent": "Disha-Sticker-Studio/1.0"}
                    )
                    with urllib.request.urlopen(request, timeout=20) as response:
                        raw = response.read(512 * 1024 + 1)
                    if len(raw) > 512 * 1024:
                        raise ValueError("source PNG too large")
                    break
                except Exception as exc:
                    errors.append(f"{source_name}: {exc}")
            if raw is None:
                failed.append((emoji, name, "; ".join(errors)))
                continue
            try:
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
