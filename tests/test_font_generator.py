import bot


def test_decorative_name_generator_returns_four_distinct_variants():
    for name in ("Samriddhi", "Aditya Kumar", "Zevora", "SAM", "Ananya", "Rahul"):
        variants = bot.build_decorative_name_variants(name)
        assert len(variants) == 4
        assert len(set(variants)) == 4
        assert all(variant.startswith(("⎯꯭̽", "⎯⁠⁠⁠")) for variant in variants)
        assert all(name not in variant for variant in variants)


def test_generator_preserves_spaces_digits_and_punctuation():
    variants = bot.build_decorative_name_variants("Aadi X 07!")
    assert len(variants) == 4
    assert all(" " in variant and "07!" in variant for variant in variants)


def test_generator_preserves_case_information():
    upper = bot.build_decorative_name_variants("SAM")
    lower = bot.build_decorative_name_variants("sam")
    assert upper != lower
    assert all("𝐒" in variant for variant in upper)


def test_generator_rotates_style_families_on_retry():
    assert bot.build_decorative_name_variants("Samriddhi", 0) != bot.build_decorative_name_variants("Samriddhi", 1)


def test_generator_handles_empty_input():
    assert bot.build_decorative_name_variants("") == []
