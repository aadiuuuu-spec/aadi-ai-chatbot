from io import BytesIO
from types import SimpleNamespace
import asyncio

import pytest
from PIL import Image

import sticker_studio


def _sample_png():
    image = Image.new("RGB", (640, 360), (90, 120, 160))
    output = BytesIO()
    image.save(output, "PNG")
    return output.getvalue()


@pytest.mark.parametrize(
    "args,expected",
    [
        (["TOP"], ("TOP", "")),
        (["TOP;", "BOTTOM"], ("TOP", "BOTTOM")),
        ([";", "BOTTOM"], ("", "BOTTOM")),
        (["TOP", ";", "BOTTOM"], ("TOP", "BOTTOM")),
    ],
)
def test_memify_parser_accepts_top_and_bottom_captions(args, expected):
    assert sticker_studio._parse_memify_text(args) == expected


@pytest.mark.parametrize("args", [[], [""], [";"], ["x" * 181]])
def test_memify_parser_rejects_empty_or_oversized_captions(args):
    with pytest.raises(ValueError):
        sticker_studio._parse_memify_text(args)


def test_memify_source_accepts_photo_static_sticker_and_image_document():
    photo = SimpleNamespace(file_id="photo")
    static = SimpleNamespace(file_id="sticker", is_animated=False, is_video=False)
    document = SimpleNamespace(
        file_id="document", mime_type="image/png", file_name="image.png"
    )
    assert sticker_studio._memify_source(SimpleNamespace(photo=[photo])) == ("photo", "image")
    assert sticker_studio._memify_source(SimpleNamespace(sticker=static)) == ("sticker", "image")
    assert sticker_studio._memify_source(SimpleNamespace(document=document)) == ("document", "image")


def test_memify_source_uses_thumbnail_for_animated_sticker():
    thumb = SimpleNamespace(file_id="thumb")
    sticker = SimpleNamespace(
        file_id="animated", is_animated=True, is_video=False,
        thumbnail=thumb, thumb=None,
    )
    assert sticker_studio._memify_source(SimpleNamespace(sticker=sticker)) == ("thumb", "image")


def test_memify_renderer_returns_telegram_sized_webp():
    from ui.render import render_meme_image

    data = render_meme_image(_sample_png(), "TOP TEXT", "bottom text")
    image = Image.open(BytesIO(data))
    assert image.format == "WEBP"
    assert image.size == (512, 512)
    assert len(data) <= 512 * 1024


def test_memify_renderer_handles_unicode_and_single_caption():
    from ui.render import render_meme_image

    data = render_meme_image(_sample_png(), "नमस्ते 🌸 مرحبا", "")
    image = Image.open(BytesIO(data))
    assert image.size == (512, 512)
    assert image.format == "WEBP"


def test_memify_renderer_rejects_invalid_media_and_empty_text():
    from ui.render import render_meme_image

    with pytest.raises(ValueError):
        render_meme_image(b"not an image", "caption", "")
    with pytest.raises(ValueError):
        render_meme_image(_sample_png(), "", "")



def test_memify_command_sends_sticker_and_does_not_save(monkeypatch):
    calls = {}

    async def fake_make(context, replied, upper, lower):
        calls.update(context=context, replied=replied, upper=upper, lower=lower)
        return b"meme-webp"

    monkeypatch.setattr(sticker_studio, "_make_memify_sticker", fake_make)

    class Message:
        def __init__(self):
            self.reply_to_message = SimpleNamespace(photo=[SimpleNamespace(file_id="photo")])
            self.sent_sticker = None
            self.errors = []

        async def reply_sticker(self, data, **kwargs):
            self.sent_sticker = (data, kwargs)

        async def reply_text(self, text, **kwargs):
            self.errors.append(text)

    msg = Message()
    context = SimpleNamespace(args=["TOP;", "BOTTOM"])
    update = SimpleNamespace(effective_message=msg)
    asyncio.run(sticker_studio.memify_command(update, context))

    assert msg.sent_sticker == (b"meme-webp", {"emoji": "😂"})
    assert calls["upper"] == "TOP"
    assert calls["lower"] == "BOTTOM"
    assert not msg.errors


def test_memify_command_requires_a_replied_message():
    class Message:
        reply_to_message = None

        def __init__(self):
            self.errors = []

        async def reply_text(self, text, **kwargs):
            self.errors.append(text)

    msg = Message()
    asyncio.run(sticker_studio.memify_command(
        SimpleNamespace(effective_message=msg),
        SimpleNamespace(args=["caption"]),
    ))
    assert msg.errors and "Reply to a photo" in msg.errors[0]
