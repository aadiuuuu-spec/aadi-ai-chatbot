import ui.render as renderer


def test_variation_selector_fallback_filters_real_selector_codepoints(monkeypatch):
    monkeypatch.setattr(renderer, "_font_has_glyph", lambda _font, value: value == "A")
    assert renderer._font_safe_cluster("A\\ufe0f", object()) == "A"


def test_wrapped_line_entity_mapping_tracks_repeated_words_and_collapsed_spaces():
    source = "same   word same"
    mapped = renderer._line_source_offsets(source, ["same word", "same"])

    assert mapped[0][0] == (0, 1)
    assert mapped[0][4] == (4, 7)
    assert mapped[0][5] == (7, 8)
    assert mapped[1] == [(12, 13), (13, 14), (14, 15), (15, 16)]


def test_wrapped_line_entity_mapping_tracks_tabs_and_paragraph_breaks():
    source = "first\\tword\\nsecond"
    mapped = renderer._line_source_offsets(source, ["first word", "second"])

    assert mapped[0][5] == (5, 6)
    assert mapped[1][0] == (11, 12)


def test_render_text_sticker_honors_rounded_argument(monkeypatch):
    calls = []

    def fake_quote(*args, **kwargs):
        calls.append(kwargs)
        return b"rendered"

    monkeypatch.setattr(renderer, "render_quote_sticker", fake_quote)
    assert renderer.render_text_sticker("sample", rounded=False) == b"rendered"
    assert calls[-1]["bubble_radius"] == 0
    assert renderer.render_text_sticker("sample", rounded=True) == b"rendered"
    assert calls[-1]["bubble_radius"] == 32
