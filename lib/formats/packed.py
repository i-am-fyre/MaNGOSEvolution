"""Space-separated number lists, the way MaNGOS stores arrays in text columns.

Columns such as ``item_instance.data`` or ``characters.exploredZones`` hold unsigned
32-bit numbers separated by spaces.  The cores write a trailing space after every
value and split on spaces when reading, skipping empty tokens (``StrSplit`` in
src/shared/Utilities/Util.cpp), so extra spaces are harmless but the number of
values is not: most loaders reject or ignore a list of the wrong length.
"""
from __future__ import annotations

from typing import Iterable, List, Optional, Tuple

UINT32_MAX = 0xFFFFFFFF


def parse(text: Optional[str]) -> List[int]:
    """Return the numbers in ``text`` (``None`` or blank gives an empty list)."""
    if not text:
        return []
    values = []
    for token in text.split():
        value = int(token)
        if not 0 <= value <= UINT32_MAX:
            raise ValueError(f"{value} is not an unsigned 32-bit number")
        values.append(value)
    return values


def dump(values: Iterable[int]) -> str:
    """Format numbers exactly like the cores do: each value followed by a space."""
    parts = []
    for value in values:
        value = int(value)
        if not 0 <= value <= UINT32_MAX:
            raise ValueError(f"{value} is not an unsigned 32-bit number")
        parts.append(f"{value} ")
    return "".join(parts)


def resize(text: Optional[str], size: int) -> Tuple[str, List[int]]:
    """Pad with zeros or cut to ``size`` values.

    Returns the new text and the non-zero values that had to be cut off, so the
    caller can report data that did not fit.
    """
    values = parse(text)
    lost = [v for v in values[size:] if v]
    values = values[:size] + [0] * (size - len(values))
    return dump(values), lost


def words_to_bytes(text: Optional[str], size: int) -> Tuple[str, List[int]]:
    """Split 32-bit words into their bytes, lowest byte first, padded or cut to ``size`` values.

    A bit mask kept as words (bit n in word n / 32) becomes the same mask kept as bytes (bit n
    in byte n / 8), the way 4.x cores store characters.taximask.  Returns the new text and the
    non-zero bytes that had to be cut off.
    """
    values = [(word >> shift) & 0xFF for word in parse(text) for shift in (0, 8, 16, 24)]
    lost = [v for v in values[size:] if v]
    values = values[:size] + [0] * (size - len(values))
    return dump(values), lost
