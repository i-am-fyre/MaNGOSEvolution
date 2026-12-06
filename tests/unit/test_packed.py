import pytest

from lib.formats import packed


def test_parse_ignores_extra_spaces_like_the_cores():
    assert packed.parse("1 2  3 ") == [1, 2, 3]
    assert packed.parse("") == []
    assert packed.parse(None) == []


def test_dump_writes_a_trailing_space_after_every_value():
    assert packed.dump([1, 0, 4294967295]) == "1 0 4294967295 "


def test_dump_rejects_values_that_are_not_uint32():
    with pytest.raises(ValueError):
        packed.dump([-1])
    with pytest.raises(ValueError):
        packed.parse("4294967296")


def test_resize_pads_with_zeros():
    text, lost = packed.resize("7 8 ", 4)
    assert text == "7 8 0 0 "
    assert lost == []


def test_resize_reports_non_zero_values_that_are_cut_off():
    text, lost = packed.resize("1 2 0 3 ", 2)
    assert text == "1 2 "
    assert lost == [3]


def test_words_to_bytes_keeps_every_bit_in_place():
    # node 25 (bit 25 of word 0) is bit 1 of byte 3; node 33 is bit 1 of byte 4
    text, lost = packed.words_to_bytes(f"{(1 << 25) | 1} 2 ", 10)
    assert packed.parse(text) == [1, 0, 0, 2, 2, 0, 0, 0, 0, 0] and lost == []


def test_words_to_bytes_reports_bytes_that_are_cut_off():
    text, lost = packed.words_to_bytes("0 4278190080 ", 5)          # 0xFF000000: byte 7
    assert packed.parse(text) == [0, 0, 0, 0, 0] and lost == [255]
