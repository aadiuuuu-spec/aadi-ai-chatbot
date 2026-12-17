import ast
import asyncio
import inspect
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


def test_groq_client_is_reused_across_calls(monkeypatch):
    created = []

    class FakeClient:
        is_closed = False

    def create_client(**kwargs):
        client = FakeClient()
        created.append((client, kwargs))
        return client

    monkeypatch.setattr(bot, "_groq_http_client", None)
    monkeypatch.setattr(bot.httpx, "AsyncClient", create_client)

    first = asyncio.run(bot.get_groq_http_client())
    second = asyncio.run(bot.get_groq_http_client())

    assert first is second
    assert len(created) == 1


def test_ai_handlers_use_shared_groq_client_not_new_async_clients():
    for handler in (bot.voice_chat_reply, bot.vision_ask, bot.translate_command):
        tree = ast.parse(inspect.getsource(handler))
        calls = [
            node.func
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
        ]
        called_names = {
            node.id if isinstance(node, ast.Name)
            else node.attr if isinstance(node, ast.Attribute)
            else None
            for node in calls
        }
        assert "get_groq_http_client" in called_names
        assert not any(
            isinstance(node, ast.Attribute)
            and node.attr == "AsyncClient"
            for node in called_names if isinstance(node, ast.Attribute)
        )


def test_action_handler_ignores_updates_without_effective_message(monkeypatch):
    monkeypatch.setattr(
        bot, "touch",
        lambda _user: (_ for _ in ()).throw(AssertionError("touch must not run")),
    )
    update = SimpleNamespace(
        effective_message=None,
        effective_chat=SimpleNamespace(id=-100123),
        effective_user=SimpleNamespace(id=123),
    )
    asyncio.run(bot.action(update, SimpleNamespace(args=[])))
