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
