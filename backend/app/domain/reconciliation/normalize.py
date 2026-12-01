"""Text normalisation used before comparing values.

Normalisation only removes differences in presentation. It never converts between
units or guesses at a value.
"""

import re
import unicodedata
from difflib import SequenceMatcher
from functools import lru_cache

# Line pairing normalises the same few strings many times over.
_CACHE_SIZE = 8192

GSTIN_PATTERN = re.compile(r"[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]")

_NUMBER = re.compile(r"\d+(?:\.\d+)?")

_LEGAL_SYNONYMS = {
    "pvt": "private",
    "ltd": "limited",
    "co": "company",
    "corp": "corporation",
    "inc": "incorporated",
}
_LEGAL_SUFFIXES = {"private", "limited", "company", "corporation", "incorporated", "llp"}

_UNIT_GROUPS = {
    "pcs": ("pcs", "pc", "piece", "pieces", "nos", "no", "number", "numbers", "each", "ea",
            "unit", "units"),
    "kg": ("kg", "kgs", "kilogram", "kilograms"),
    "g": ("g", "gm", "gms", "gram", "grams"),
    "m": ("m", "mtr", "mtrs", "meter", "meters", "metre", "metres"),
    "l": ("l", "ltr", "ltrs", "litre", "litres", "liter", "liters"),
    "box": ("box", "boxes"),
    "set": ("set", "sets"),
    "pair": ("pair", "pairs", "pr"),
    "roll": ("roll", "rolls"),
    "pack": ("pack", "packs", "pkt", "pkts", "packet", "packets"),
}  # fmt: skip
_UNITS = {alias: unit for unit, aliases in _UNIT_GROUPS.items() for alias in aliases}


def _words(text: str) -> str:
    """Lower-cased words separated by single spaces. Decimal points are kept.

    Combining marks are kept so that scripts such as Devanagari stay intact.
    """
    text = unicodedata.normalize("NFKC", text).casefold()
    kept = []
    for index, char in enumerate(text):
        is_decimal_point = (
            char == "."
            and 0 < index < len(text) - 1
            and text[index - 1].isdigit()
            and text[index + 1].isdigit()
        )
        keep = unicodedata.category(char)[0] in "LMN" or is_decimal_point
        kept.append(char if keep else " ")
    return " ".join("".join(kept).split())


@lru_cache(maxsize=_CACHE_SIZE)
def identifier(value: str | None) -> str | None:
    """Document numbers, item codes and GSTINs: ignore case, spaces and punctuation."""
    if value is None:
        return None
    text = unicodedata.normalize("NFKC", value).upper()
    cleaned = "".join(char for char in text if char.isalnum())
    return cleaned or None


@lru_cache(maxsize=_CACHE_SIZE)
def description(value: str | None) -> str | None:
    if value is None:
        return None
    return _words(value) or None


@lru_cache(maxsize=_CACHE_SIZE)
def numbers_in(value: str) -> tuple[str, ...]:
    """Sizes and grades such as M8 or 1.5 mm distinguish otherwise similar items."""
    return tuple(sorted(_NUMBER.findall(value)))


def vendor_name(value: str | None) -> str | None:
    if value is None:
        return None
    words = _words(value.replace("&", " and ")).split()
    if words[:2] == ["m", "s"]:  # "M/s Sharma Traders"
        words = words[2:]
    words = [_LEGAL_SYNONYMS.get(word, word) for word in words]
    for index in range(len(words) - 1):  # "(P) Ltd"
        if words[index] == "p" and words[index + 1] == "limited":
            words[index] = "private"
    return " ".join(words) or None


def vendor_core_name(value: str) -> str:
    """A normalised vendor name without its legal form."""
    words = value.split()
    while words and words[-1] in _LEGAL_SUFFIXES:
        words.pop()
    return " ".join(words) or value


def similarity(left: str, right: str, floor: float = 0.0) -> float:
    """0 to 1, independent of word order and of which argument comes first.

    Returns 0 without the expensive comparison when the score cannot reach `floor`.
    """
    first, second = sorted((left, right))
    direct = SequenceMatcher(None, first, second, autojunk=False)
    # An upper bound from character counts, which reordering words does not change.
    if floor and (direct.real_quick_ratio() < floor or direct.quick_ratio() < floor):
        return 0.0
    first_sorted, second_sorted = sorted(
        (" ".join(sorted(left.split())), " ".join(sorted(right.split())))
    )
    reordered = SequenceMatcher(None, first_sorted, second_sorted, autojunk=False)
    return max(direct.ratio(), reordered.ratio())


def unit(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.casefold().replace(".", "").strip()
    return _UNITS.get(cleaned, cleaned) or None


def gstin_is_well_formed(value: str) -> bool:
    cleaned = identifier(value)
    return cleaned is not None and GSTIN_PATTERN.fullmatch(cleaned) is not None
