import pytest

from lib.formats import item_data, packed

# Real MaNGOS Zero rows (item_instance.data)
HEARTHSTONE = ("8 1073741824 3 6948 1065353216 0 1 0 1 0 0 0 0 0 1 0 0 0 0 0 0 1 0 0 0 0 0 0 0 0 0 0 0 0 0 0 "
               "0 0 0 0 0 0 0 0 0 0 0 0 ")
BAG = ("38 1073741824 7 2102 1065353216 0 3 0 3 0 0 0 0 0 4 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 "
       "0 0 0 0 0 6 0 " + "0 " * 56)
RANDOM_PROPERTY = ("267812 1073741824 3 9800 1065353216 0 153 0 153 0 0 0 0 0 1 0 0 0 0 0 0 1 0 0 0 0 0 0 0 0 0 94 0 "
                   "0 98 0 0 0 0 0 0 0 0 0 763 0 0 0 ")
TEMP_ENCHANT = ("630179 1073741824 3 11684 1065353216 0 366 0 366 0 0 0 0 0 1 0 0 0 0 0 0 1 0 0 0 525 1222 0 0 0 "
                "0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 55 105 ")


def convert(text):
    values = packed.parse(text)
    out, notes = item_data.convert_m0_to_m1(values)
    return values, out, notes


def enchant(values, slot, start=item_data.M1_ENCHANT_START):
    return values[start + slot * 3:start + slot * 3 + 3]


def test_samples_have_the_mangos_zero_lengths():
    assert len(packed.parse(HEARTHSTONE)) == 48
    assert len(packed.parse(BAG)) == 106


def test_plain_item_gets_the_mangos_one_length_and_keeps_its_fields():
    old, new, notes = convert(HEARTHSTONE)
    assert len(new) == item_data.M1_ITEM_VALUES == 60
    assert new[:22] == old[:22]                      # guid, type, entry, owner, stack, flags ...
    assert new[55:60] == old[43:48]                  # seed, random property, text, durability
    assert notes == []


def test_random_property_enchants_move_to_the_mangos_one_slots():
    old, new, _ = convert(RANDOM_PROPERTY)
    assert enchant(old, 3, item_data.M0_ENCHANT_START) == [94, 0, 0]
    assert enchant(new, 8) == [94, 0, 0]
    assert enchant(new, 9) == [98, 0, 0]
    assert all(v == 0 for v in new[22 + 2 * 3:22 + 6 * 3])   # sockets and socket bonus stay empty
    assert new[56] == 763                                     # ITEM_FIELD_RANDOM_PROPERTIES_ID


def test_temporary_enchant_and_durability_are_kept():
    _, new, _ = convert(TEMP_ENCHANT)
    assert enchant(new, 1) == [525, 1222, 0]
    assert new[58:60] == [55, 105]                   # durability, max durability


def test_bag_keeps_its_size_and_drops_its_slot_guids():
    old, new, _ = convert(BAG)
    assert len(new) == item_data.M1_BAG_VALUES == 134
    assert new[2] == 7                               # container type mask
    assert new[60] == 6                              # CONTAINER_FIELD_NUM_SLOTS
    assert all(v == 0 for v in new[62:])


def test_enchant_in_a_slot_without_a_tbc_home_is_reported():
    values = packed.parse(HEARTHSTONE)
    values[22 + 6 * 3] = 1234                        # M0 PROP_ENCHANTMENT_SLOT_3
    out, notes = item_data.convert_m0_to_m1(values)
    assert 1234 not in out
    assert len(notes) == 1


@pytest.mark.parametrize("old,new", [
    (0, 0), (18, 18), (19, 19), (23, 23), (38, 38),      # equipment, bags, backpack: unchanged
    (39, 39), (62, 62),                                  # bank item slots: unchanged
    (63, 67), (68, 72),                                  # bank bag slots
    (69, 74), (80, 85),                                  # buyback
    (81, 86), (96, 101),                                 # keyring
])
def test_inventory_slots_follow_the_bigger_tbc_bank(old, new):
    assert item_data.m0_to_m1_slot(old) == new


def test_wrong_length_is_refused():
    with pytest.raises(item_data.ItemDataError):
        item_data.convert_m0_to_m1([0] * 47)


# --- MaNGOS One -> MaNGOS Two ----------------------------------------------------------

def m1_values(bag=False):
    values, _ = item_data.convert_m0_to_m1(packed.parse(BAG if bag else RANDOM_PROPERTY))
    return values


def test_m1_item_gets_the_mangos_two_length_and_keeps_its_fields():
    old = m1_values()
    old[item_data.M1_ITEM_TEXT_ID] = 7
    new, notes = item_data.convert_m1_to_m2(old)
    assert len(new) == item_data.M2_ITEM_VALUES == 64
    assert new[:22] == old[:22]
    assert new[58:60] == old[55:57]                  # property seed, random property id
    assert new[60:62] == old[58:60]                  # durability, max durability
    assert new[62:64] == [0, 0]                      # created played time, pad
    assert 7 not in new                              # the text id has no field in WotLK
    assert notes == []


def test_random_property_enchants_move_past_the_prismatic_slot():
    old = m1_values()
    new, _ = item_data.convert_m1_to_m2(old)
    assert enchant(old, 8) == [94, 0, 0] and enchant(old, 9) == [98, 0, 0]
    assert enchant(new, 9, item_data.M2_ENCHANT_START) == [94, 0, 0]
    assert enchant(new, 10, item_data.M2_ENCHANT_START) == [98, 0, 0]
    assert enchant(new, 6, item_data.M2_ENCHANT_START) == [0, 0, 0]


@pytest.mark.parametrize("slot", range(6))
def test_permanent_temporary_and_socket_enchants_keep_their_slot(slot):
    old = [0] * item_data.M1_ITEM_VALUES
    old[22 + slot * 3:25 + slot * 3] = [100 + slot, 5, 1]
    new, _ = item_data.convert_m1_to_m2(old)
    assert enchant(new, slot, item_data.M2_ENCHANT_START) == [100 + slot, 5, 1]


def test_m1_bag_keeps_its_size():
    old = m1_values(bag=True)
    new, _ = item_data.convert_m1_to_m2(old)
    assert len(new) == item_data.M2_BAG_VALUES == 138
    assert new[64] == old[60] == 6                   # CONTAINER_FIELD_NUM_SLOTS
    assert all(v == 0 for v in new[66:])


def test_m1_wrong_length_is_refused():
    with pytest.raises(item_data.ItemDataError):
        item_data.convert_m1_to_m2([0] * 48)
