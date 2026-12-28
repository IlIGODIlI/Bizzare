"""Font and mapping engine. It has no user interface code, so it can be tested and reused."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from pathlib import Path

from fontTools.ttLib import TTFont

# ============================================================================
# Auto-detect system font
# ============================================================================

def find_system_font() -> Path | None:
    """
    Locate a usable TTF font on the system without user interaction.

    Searches the Windows Fonts directory first, then common cross-platform
    locations. Returns the first font found that contains the required
    visual glyphs.
    """
    candidates = [
        # Windows
        "C:/Windows/Fonts/arial.ttf",
        "C:/Windows/Fonts/consola.ttf",
        "C:/Windows/Fonts/cour.ttf",
        "C:/Windows/Fonts/times.ttf",
        "C:/Windows/Fonts/calibri.ttf",
        "C:/Windows/Fonts/verdana.ttf",
        "C:/Windows/Fonts/tahoma.ttf",
        # macOS
        "/Library/Fonts/Arial.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
        # Linux
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ]

    for candidate in candidates:
        p = Path(candidate)
        if p.exists():
            try:
                font = TTFont(str(p))
                cmaps = [t for t in font["cmap"].tables if t.isUnicode()]
                if cmaps:
                    # Check that the font has at least the visual alphabet
                    has_all = True
                    for ch in VISUAL_ALPHABET:
                        found = False
                        for t in cmaps:
                            if ord(ch) in t.cmap:
                                found = True
                                break
                        if not found:
                            has_all = False
                            break
                    if has_all:
                        return p
            except Exception:
                continue

    # Fallback: scan the Windows Fonts directory
    fonts_dir = Path("C:/Windows/Fonts")
    if fonts_dir.exists():
        for ttf in fonts_dir.glob("*.ttf"):
            try:
                font = TTFont(str(ttf))
                cmaps = [t for t in font["cmap"].tables if t.isUnicode()]
                if cmaps:
                    return ttf
            except Exception:
                continue

    return None


# ============================================================================
# Cryptographic mapping engine
# ============================================================================

SOURCE_ALPHABET = list("ABCDEFGHIJKLMNOPQRSTUVWXYZ")

# 26 very obvious ASCII visual glyphs.
# These are only glyph sources for the prototype.
VISUAL_ALPHABET = list(
    "!@#$%^&*()-_=+[]{};:,.?/<>~"
)[:26]


def new_salt() -> bytes:
    """Create a fresh 128-bit profile salt."""
    return secrets.token_bytes(16)


def derive_master_key(pin: str, salt: bytes) -> bytes:
    """
    Convert the user's PIN into a 256-bit key.

    The PIN itself is NOT used as the mapping key.
    """
    if not pin.isdigit():
        raise ValueError("PIN must contain digits only.")

    if len(pin) < 8:
        raise ValueError("PIN must contain at least 8 digits.")

    # Prototype parameters. These can be hardened after profiling on target
    # machines. The salt is public profile metadata, not a secret.
    return hashlib.scrypt(
        pin.encode("utf-8"),
        salt=salt,
        n=2**14,
        r=8,
        p=1,
        dklen=32,
    )


def prf_stream(key: bytes, domain: str, length: int) -> bytes:
    """Expand HMAC-SHA256 into deterministic pseudorandom bytes."""
    result = bytearray()
    counter = 0

    while len(result) < length:
        msg = (
            domain.encode("utf-8")
            + b"|"
            + counter.to_bytes(8, "big")
        )
        result.extend(hmac.new(key, msg, hashlib.sha256).digest())
        counter += 1

    return bytes(result[:length])


def uniform_index(stream: bytes, upper_bound: int, offset: int):
    """Unbiased deterministic integer in [0, upper_bound)."""
    limit = 2**32 - (2**32 % upper_bound)

    while offset + 4 <= len(stream):
        value = int.from_bytes(
            stream[offset:offset + 4],
            "big",
        )
        offset += 4

        if value < limit:
            return value % upper_bound, offset

    raise RuntimeError("Random stream exhausted.")


def generate_mapping(
    master_key: bytes,
    mapping_id: str,
) -> dict[str, str]:
    """
    Generate a deterministic one-to-one mapping.

    Same:
        master key + mapping ID
    gives the same mapping.

    Different:
        key or mapping ID
    gives a different mapping.
    """
    targets = list(VISUAL_ALPHABET)

    stream = prf_stream(
        master_key,
        f"Bizzare:mapping:{mapping_id}",
        4096,
    )

    offset = 0

    for i in range(len(targets) - 1, 0, -1):
        j, offset = uniform_index(
            stream,
            i + 1,
            offset,
        )
        targets[i], targets[j] = targets[j], targets[i]

    return dict(zip(SOURCE_ALPHABET, targets))


def reverse_mapping(mapping: dict[str, str]) -> dict[str, str]:
    """Create the inverse mapping: visual -> normal."""
    return {v: k for k, v in mapping.items()}


def encipher(text: str, mapping: dict[str, str]) -> str:
    """Write text as symbols. Case is lost, because both cases share one symbol."""
    return "".join(mapping.get(ch.upper(), ch) for ch in text)


def ambiguous_characters(text: str) -> set[str]:
    """Characters that are also cipher symbols, so they would come back as letters."""
    return set(text) & set(VISUAL_ALPHABET)


def decipher(symbols: str, mapping: dict[str, str]) -> str:
    """Turn symbols back into capital letters. Everything else passes through."""
    reverse = reverse_mapping(mapping)
    return "".join(reverse.get(ch, ch) for ch in symbols)


# ============================================================================
# Font engine
# ============================================================================

def find_unicode_cmaps(font: TTFont):
    """Return all Unicode cmap subtables."""
    tables = [
        table
        for table in font["cmap"].tables
        if table.isUnicode()
    ]

    if not tables:
        raise RuntimeError(
            "The selected font has no Unicode cmap table."
        )

    return tables


def get_glyph_for_character(
    cmap_tables,
    character: str,
) -> str:
    """
    Find the glyph name for a character.

    Search every Unicode cmap table because fonts can contain several
    subtables (Windows Unicode, Unicode BMP, format 4, format 12, etc.).
    """
    codepoint = ord(character)

    for table in cmap_tables:
        glyph_name = table.cmap.get(codepoint)
        if glyph_name:
            return glyph_name

    raise RuntimeError(
        f"The selected base font does not contain glyph {character!r}."
    )


def remap_font(
    base_font_path: Path,
    output_path: Path,
    mapping: dict[str, str],
    family_name: str,
):
    """
    Create a TTF where A-Z render using the glyphs belonging to the
    corresponding visual source characters.

    Example:
        mapping["A"] == "@"

    means:
        Unicode A -> glyph normally used for @
    """
    font = TTFont(str(base_font_path))

    unicode_cmaps = find_unicode_cmaps(font)

    # Resolve visual glyph names BEFORE changing any cmap.
    glyph_for_visual = {}

    for visual_character in VISUAL_ALPHABET:
        glyph_for_visual[visual_character] = get_glyph_for_character(
            unicode_cmaps,
            visual_character,
        )

    # Update every Unicode cmap table (both uppercase and lowercase).
    for normal_character, visual_character in mapping.items():
        upper_codepoint = ord(normal_character.upper())
        lower_codepoint = ord(normal_character.lower())
        visual_glyph_name = glyph_for_visual[visual_character]

        for table in unicode_cmaps:
            # Map both cases to the same visual glyph.
            table.cmap[upper_codepoint] = visual_glyph_name
            table.cmap[lower_codepoint] = visual_glyph_name

    # Set font family/name records.
    if "name" in font:
        name_table = font["name"]

        replacements = {
            1: family_name,
            2: "Regular",
            4: f"{family_name} Regular",
            6: family_name.replace(" ", "-"),
        }

        for record in name_table.names:
            if record.nameID in replacements:
                value = replacements[record.nameID]

                try:
                    record.string = value.encode(record.getEncoding())
                except Exception:
                    record.string = value.encode("utf-16-be")

    output_path.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    font.save(str(output_path))

    # Reload the saved font immediately. If this fails, don't tell the user
    # that generation succeeded.
    verify_generated_font(
        output_path,
        mapping,
    )


def verify_generated_font(
    font_path: Path,
    mapping: dict[str, str],
):
    """
    Verify the actual saved TTF, not merely the in-memory font.

    This catches the class of bug where a font saves successfully but the
    desired Unicode mappings aren't actually present after reload.
    """
    font = TTFont(str(font_path))
    unicode_cmaps = find_unicode_cmaps(font)

    for normal_character, expected_visual in mapping.items():
        # Verify both uppercase and lowercase codepoints.
        for variant in (normal_character.upper(), normal_character.lower()):
            codepoint = ord(variant)

            found = False

            for table in unicode_cmaps:
                glyph_name = table.cmap.get(codepoint)

                if glyph_name is None:
                    continue

                # The visual character must resolve to the same glyph name in
                # the saved font.
                visual_glyph = get_glyph_for_character(
                    unicode_cmaps,
                    expected_visual,
                )

                if glyph_name == visual_glyph:
                    found = True
                    break

            if not found:
                raise RuntimeError(
                    f"Font verification failed for {variant}."
                )
