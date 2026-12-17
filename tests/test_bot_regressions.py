from types import SimpleNamespace

import bot


def test_reaction_sticker_and_auto_reaction_maps_are_independent():
    assert isinstance(bot.PACK_REACTION_EMOJIS["laugh"], list)
    assert "😂" in bot.PACK_REACTION_EMOJIS["laugh"]
    assert bot.AUTO_REACTION_EMOJI["laugh"] == "😂"
    assert isinstance(bot.AUTO_REACTION_EMOJI["laugh"], str)


def test_action_mentions_handles_non_message_updates():
    update = SimpleNamespace(effective_user=None, effective_message=None)
    context = SimpleNamespace(args=[])
    assert bot.action_mentions(update, context) == (None, None, None)


def test_number_game_thumbnail_dimensions_and_mode():
    image = bot.render_number_game_thumbnail()
    assert image.size == (1280, 720)
    assert image.mode == "RGB"
