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
