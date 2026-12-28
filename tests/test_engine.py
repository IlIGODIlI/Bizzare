import string
import sys
from pathlib import Path

import pytest
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTFont

sys.path.insert(0, str(Path(__file__).parent.parent))
import engine  # noqa: E402

SALT = bytes(range(16))


@pytest.fixture(scope="module")
def mapping():
    return engine.generate_mapping(engine.derive_master_key("12345678", SALT), "font-001")


@pytest.fixture
def base_font(tmp_path):
    """A minimal font: every character is a square of a different width."""
    characters = string.ascii_letters + "".join(engine.VISUAL_ALPHABET)
    names = {ord(ch): f"g{ord(ch)}" for ch in characters}
    order = [".notdef", *names.values()]
    glyphs = {}
    for index, name in enumerate(order):
        pen = TTGlyphPen(None)
        pen.moveTo((0, 0))
        pen.lineTo((0, 500))
        pen.lineTo((100 + index, 500))
        pen.closePath()
        glyphs[name] = pen.glyph()
    builder = FontBuilder(1000, isTTF=True)
    builder.setupGlyphOrder(order)
    builder.setupCharacterMap(names)
    builder.setupGlyf(glyphs)
    builder.setupHorizontalMetrics({name: (600, 0) for name in order})
    builder.setupHorizontalHeader(ascent=800, descent=-200)
    builder.setupNameTable({"familyName": "Test", "styleName": "Regular"})
    builder.setupOS2()
    builder.setupPost()
    path = tmp_path / "base.ttf"
    builder.save(path)
    return path


def test_mapping_uses_every_symbol_once(mapping):
    assert sorted(mapping) == list(string.ascii_uppercase)
    assert sorted(mapping.values()) == sorted(engine.VISUAL_ALPHABET)
    assert len(set(engine.VISUAL_ALPHABET)) == 26


def test_mapping_never_changes_between_versions(mapping):
    # People share a PIN, salt and ID. If this fails, their existing fonts stop matching.
    assert "".join(mapping[ch] for ch in string.ascii_uppercase) == '#<>^-}]:*%&[=;/_+.(!@$,){?'


@pytest.mark.parametrize("pin, salt, mapping_id", [
    ("12345679", SALT, "font-001"),
    ("12345678", bytes(16), "font-001"),
    ("12345678", SALT, "font-002"),
])
def test_every_input_matters(mapping, pin, salt, mapping_id):
    assert engine.generate_mapping(engine.derive_master_key(pin, salt), mapping_id) != mapping


@pytest.mark.parametrize("pin", ["", "1234567", "abcdefgh", "1234 5678"])
def test_weak_pins_are_rejected(pin):
    with pytest.raises(ValueError):
        engine.derive_master_key(pin, SALT)


def test_shuffle_is_not_biased():
    """'A' should land on each of 26 symbols about equally often."""
    counts = dict.fromkeys(engine.VISUAL_ALPHABET, 0)
    for i in range(5200):
        counts[engine.generate_mapping(b"k" * 32, str(i))["A"]] += 1
    chi_squared = sum((n - 200) ** 2 / 200 for n in counts.values())
    assert chi_squared < 52.6  # 99.9% limit for 25 degrees of freedom


def test_text_round_trip(mapping):
    symbols = engine.encipher("Meet me at 9", mapping)
    assert not set(symbols) & set(string.ascii_letters)
    assert engine.decipher(symbols, mapping) == "MEET ME AT 9"


def test_ambiguous_punctuation_is_reported():
    assert engine.ambiguous_characters("Hi. You?") == {".", "?"}


def test_font_shows_symbols_but_keeps_the_text(mapping, base_font, tmp_path):
    output = tmp_path / "out.ttf"
    engine.remap_font(base_font, output, mapping, "Bizzare test")
    before, after = TTFont(base_font).getBestCmap(), TTFont(output).getBestCmap()
    for letter, symbol in mapping.items():
        assert after[ord(letter)] == after[ord(letter.lower())] == before[ord(symbol)]
    assert TTFont(output)["name"].getDebugName(1) == "Bizzare test"


def test_verification_catches_a_wrong_font(mapping, base_font):
    with pytest.raises(RuntimeError, match="verification failed"):
        engine.verify_generated_font(base_font, mapping)
