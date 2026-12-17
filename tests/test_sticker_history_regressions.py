from types import SimpleNamespace

from sticker_studio import COLORS, _hydrate_quote_from_history
from ui.theme import SOLID_COLORS


def test_quote_history_hydration_preserves_forward_attribution():
    forward_origin = object()
    forward_from = SimpleNamespace(id=900, full_name="Original Sender")
    forward_from_chat = SimpleNamespace(id=-900, title="Original Channel")
    sender_chat = SimpleNamespace(id=-901, title="Posting Channel")
    forward_date = object()
    message = SimpleNamespace(
        message_id=42,
        from_user=SimpleNamespace(id=123, full_name="Forwarder", username="forwarder"),
        text="forwarded text",
        forward_origin=forward_origin,
        forward_from=forward_from,
        forward_from_chat=forward_from_chat,
        forward_sender_name="Hidden Original Sender",
        forward_date=forward_date,
        sender_chat=sender_chat,
        is_automatic_forward=True,
        reply_to_message=None,
    )
    row = {
        "msg_id": 42,
        "user_id": 123,
        "name": "Forwarder",
        "text": "forwarded text",
        "entities_json": "[]",
        "reply_to_id": None,
    }

    hydrated = _hydrate_quote_from_history(
        message, -100123, lambda chat_id, message_id: row
    )

    assert hydrated.forward_origin is forward_origin
    assert hydrated.forward_from is forward_from
    assert hydrated.forward_from_chat is forward_from_chat
    assert hydrated.forward_sender_name == "Hidden Original Sender"
    assert hydrated.forward_date is forward_date
    assert hydrated.sender_chat is sender_chat
    assert hydrated.is_automatic_forward is True


def test_sticker_studio_colors_are_derived_from_shared_theme_tokens():
    assert set(COLORS) == set(SOLID_COLORS)
    assert all(COLORS[name] == rgba[:3] for name, rgba in SOLID_COLORS.items())
