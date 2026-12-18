import bot


def test_decorative_name_generator_returns_four_complete_variants():
    for name in ("Samriddhi", "Aditya Kumar", "Zevora", "SAM"):
        variants = bot.build_decorative_name_variants(name)
        assert len(variants) == 4
        assert all(variant.startswith(("⎯꯭̽", "⎯⁠⁠⁠")) for variant in variants)
        assert all(any(mark in variant for mark in ("🍁", "ᚖᚗ")) for variant in variants)
        assert len(set(variants)) == 4


def test_decorative_name_generator_preserves_spaces_and_non_latin_characters():
    variants = bot.build_decorative_name_variants("Aadi X 07")
    assert len(variants) == 4
    assert all(" " in variant for variant in variants)
    assert all("07" in variant for variant in variants)


def test_decorative_name_generator_rotates_styles_on_retry():
    first = bot.build_decorative_name_variants("Samriddhi", 0)
    second = bot.build_decorative_name_variants("Samriddhi", 1)
    assert first != second
    assert len(set(second)) == 4


def test_decorative_name_generator_handles_empty_input():
    assert bot.build_decorative_name_variants("") == []
