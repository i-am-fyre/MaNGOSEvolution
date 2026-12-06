"""Convert ``item_instance.data`` between cores.

``data`` is the item's update-field array.  Each core has its own layout and length, and
on load the core rejects any other length (``Object::LoadValues``); the inventory loader
then deletes the item (``Player::_LoadInventory``).  So every item must be rewritten.

Layouts below come from src/game/Object/UpdateFields.h and src/game/Object/Item.h of each core.
"""
from __future__ import annotations

from typing import List, Tuple

ENCHANT_VALUES = 3            # id, duration, charges per slot (EnchantmentOffset)
OBJECT_FIELD_ENTRY = 3        # item template id, same index in M0-M2 (Core.item_entry for any core)
ITEM_FIELD_OWNER = 6          # owner guid (low part), same index in M0-M2
ITEM_FIELD_STACK_COUNT = 14   # same index in M0-M2

# --- MaNGOS Zero (1.12.1) -------------------------------------------------------------
M0_ITEM_VALUES = 48           # ITEM_END
M0_BAG_VALUES = 106           # CONTAINER_END
M0_ENCHANT_START = 22         # ITEM_FIELD_ENCHANTMENT = OBJECT_END + 0x10
M0_ENCHANT_SLOTS = 7          # MAX_ENCHANTMENT_SLOT
M0_TAIL_START = 43            # PROPERTY_SEED, RANDOM_PROPERTIES_ID, ITEM_TEXT_ID, DURABILITY, MAXDURABILITY
M0_BAG_NUM_SLOTS = 48         # CONTAINER_FIELD_NUM_SLOTS = ITEM_END + 0

# --- MaNGOS One (2.4.3) ---------------------------------------------------------------
M1_ITEM_VALUES = 60
M1_BAG_VALUES = 134
M1_ENCHANT_START = 22         # ITEM_FIELD_ENCHANTMENT_1_1 = OBJECT_END + 0x10
M1_ENCHANT_SLOTS = 11
M1_TAIL_START = 55            # same five fields, after the larger enchantment block
M1_BAG_NUM_SLOTS = 60

M1_ITEM_TEXT_ID = 57          # ITEM_FIELD_ITEM_TEXT_ID: the mail id of a copied letter (Plain Letter)

# --- MaNGOS Two (3.3.5a) --------------------------------------------------------------
M2_ITEM_VALUES = 64
M2_BAG_VALUES = 138
M2_ENCHANT_START = 22         # ITEM_FIELD_ENCHANTMENT_1_1 = OBJECT_END + 0x10
M2_ENCHANT_SLOTS = 12
M2_PROPERTY_SEED = 58         # PROPERTY_SEED, RANDOM_PROPERTIES_ID (ITEM_TEXT_ID is gone)
M2_DURABILITY = 60            # DURABILITY, MAXDURABILITY, then CREATE_PLAYED_TIME and a pad
M2_BAG_NUM_SLOTS = 64
M2_RANDOM_PROPERTIES_ID = 59  # > 0: ItemRandomProperties id, < 0: ItemRandomSuffix id (stored as uint32)

# --- MaNGOS Three (4.3.4) -------------------------------------------------------------
M3_ITEM_VALUES = 74
M3_BAG_VALUES = 148
M3_OBJECT_END = 8             # GUID 0-1, DATA 2-3 (new), TYPE 4, ENTRY 5, SCALE_X 6, PADDING 7
M3_ENCHANT_START = 24         # ITEM_FIELD_ENCHANTMENT_1_1 = OBJECT_END + 0x10
M3_ENCHANT_SLOTS = 15         # MAX_ENCHANTMENT_SLOT
M3_PROPERTY_SEED = 69         # PROPERTY_SEED, RANDOM_PROPERTIES_ID, DURABILITY, MAXDURABILITY,
M3_TAIL_VALUES = 5            # CREATE_PLAYED_TIME (ITEM_END = OBJECT_END + 0x42 = 74)
M3_BAG_NUM_SLOTS = 74         # CONTAINER_FIELD_NUM_SLOTS, CONTAINER_ALIGN_PAD, then the slot guids

# --- MaNGOS Four (5.4.8) --------------------------------------------------------------
M4_ITEM_VALUES = 69
M4_BAG_VALUES = 142
M4_ENCHANT_START = 24
M4_ENCHANT_SLOTS = 13         # ITEM_FIELD_ENCHANTMENT_1_1 .. 13_3, although its enum still has 15
M4_PROPERTY_SEED = 63         # PROPERTY_SEED .. CREATE_PLAYED_TIME, then MODIFIERS_MASK (68)
M4_BAG_SLOTS = 69             # CONTAINER_FIELD_SLOT (72 values) comes first ...
M4_BAG_NUM_SLOTS = 141        # ... then CONTAINER_FIELD_NUM_SLOTS (CONTAINER_END = 142)

#: Object header (6 values) plus owner, contained, creator, gift creator, stack count,
#: duration, spell charges and flags: identical offsets in M0, M1 and M2.
SHARED_HEAD = 22
TAIL_VALUES = 5

#: Where each M0 enchantment slot lives in M1 (EnchantmentSlot enums in Item.h).
#: M1 inserted three socket slots and a socket bonus slot (2-5) and moved the random
#: property enchantments: M0 puts them in PROP_ENCHANTMENT_SLOT_0..2 (3-5,
#: Item::SetItemRandomProperties), M1 in PROP_ENCHANTMENT_SLOT_2..4 (8-10).
M0_TO_M1_ENCHANT_SLOT = {
    0: 0,    # PERM_ENCHANTMENT_SLOT  (enchanter's permanent enchant)
    1: 1,    # TEMP_ENCHANTMENT_SLOT  (poisons, sharpening stones, oils)
    3: 8,    # random property enchant 1
    4: 9,    # random property enchant 2
    5: 10,   # random property enchant 3
}

#: Where each M1 enchantment slot lives in M2 (EnchantmentSlot in Item.h): WotLK inserted
#: PRISMATIC_ENCHANTMENT_SLOT (6, the extra socket of belt buckles and blacksmith sockets)
#: before the five random property slots, which move from 6-10 to 7-11.
M1_TO_M2_ENCHANT_SLOT = {slot: slot if slot < 6 else slot + 1 for slot in range(M1_ENCHANT_SLOTS)}


#: Where each M2 enchantment slot lives in M3 (EnchantmentSlot in Item.h).  Cataclysm added
#: slots for reforging (8) and transmogrification (9) and moved the five random property
#: slots from 7-11 to 10-14.  The cores fill them differently, and each item goes where the
#: new core itself would put it (Item::SetItemRandomProperties):
#: - "of the Bear" style random properties: M2 uses PROP_ENCHANTMENT_SLOT_2..4 (9-11), M3
#:   PROP_ENCHANTMENT_SLOT_1..3 (11-13);
#: - random suffixes: PROP_ENCHANTMENT_SLOT_0..2 in both (7-9 -> 10-12).
M2_TO_M3_ENCHANT_SLOT = {slot: slot if slot < 7 else slot + 3 for slot in range(M2_ENCHANT_SLOTS)}
M2_TO_M3_RANDOM_PROPERTY_SLOT = {**{slot: slot for slot in range(7)}, 9: 11, 10: 12, 11: 13}

#: M3 and M4 share the EnchantmentSlot enum, but M4 stores only 13 slots: its slots 13 and 14
#: fall on PROPERTY_SEED .. MODIFIERS_MASK.  They have no place of their own.
M3_TO_M4_ENCHANT_SLOT = {slot: slot for slot in range(M4_ENCHANT_SLOTS)}


#: character_inventory.slot ranges that moved (player slot enums in src/game/Object/Player.h).
#: TBC grew the bank from 24 to 28 item slots and from 6 to 7 bag slots, which shifted
#: every range after it.  Only slots directly on the character (bag = 0) are affected.
M0_TO_M1_SLOT_SHIFTS = (
    (63, 68, 4),     # bank bag slots   63-68 -> 67-72
    (69, 80, 5),     # buyback          69-80 -> 74-85
    (81, 96, 5),     # keyring          81-96 -> 86-101
)


def m0_to_m1_slot(slot: int) -> int:
    for first, last, shift in M0_TO_M1_SLOT_SHIFTS:
        if first <= slot <= last:
            return slot + shift
    return slot


class ItemDataError(ValueError):
    """The stored item data cannot be converted (it is already corrupt in the source)."""


def is_valid_m0(values: List[int]) -> bool:
    return len(values) in (M0_ITEM_VALUES, M0_BAG_VALUES)


def _move_enchants(values: List[int], out: List[int], slots: int, slot_map: dict,
                   start: int, target_start: int, core: str) -> List[str]:
    notes = []
    for slot in range(slots):
        first = start + slot * ENCHANT_VALUES
        enchant = values[first:first + ENCHANT_VALUES]
        if not any(enchant):
            continue
        target = slot_map.get(slot)
        if target is None:
            notes.append(f"enchantment slot {slot} {enchant} has no {core} equivalent")
            continue
        dest = target_start + target * ENCHANT_VALUES
        out[dest:dest + ENCHANT_VALUES] = enchant
    return notes


def convert_m0_to_m1(values: List[int]) -> Tuple[List[int], List[str]]:
    """Return the M1 values for an M0 item or bag, plus notes about anything not carried over."""
    count = len(values)
    if count not in (M0_ITEM_VALUES, M0_BAG_VALUES):
        raise ItemDataError(
            f"has {count} values; a MaNGOS Zero item has {M0_ITEM_VALUES} and a bag {M0_BAG_VALUES}")
    is_bag = count == M0_BAG_VALUES
    out = [0] * (M1_BAG_VALUES if is_bag else M1_ITEM_VALUES)
    notes: List[str] = []

    out[:SHARED_HEAD] = values[:SHARED_HEAD]
    notes += _move_enchants(values, out, M0_ENCHANT_SLOTS, M0_TO_M1_ENCHANT_SLOT,
                            M0_ENCHANT_START, M1_ENCHANT_START, "MaNGOS One")
    out[M1_TAIL_START:M1_TAIL_START + TAIL_VALUES] = values[M0_TAIL_START:M0_TAIL_START + TAIL_VALUES]

    if is_bag:
        out[M1_BAG_NUM_SLOTS] = values[M0_BAG_NUM_SLOTS]           # CONTAINER_FIELD_NUM_SLOTS
        out[M1_BAG_NUM_SLOTS + 1] = values[M0_BAG_NUM_SLOTS + 1]   # CONTAINER_ALIGN_PAD
        # The slot GUIDs stay 0: M1 clears them on load and refills the bag from
        # character_inventory (Bag::LoadFromDB).

    return out, notes


def convert_m1_to_m2(values: List[int]) -> Tuple[List[int], List[str]]:
    """Return the M2 values for an M1 item or bag, plus notes about anything not carried over.

    ITEM_FIELD_ITEM_TEXT_ID has no place in M2, which keeps an item's text in
    item_instance.text; the caller moves the text there.  ITEM_FIELD_CREATE_PLAYED_TIME
    (when the item was created, for refunds) starts at 0 like on any item older than WotLK.
    """
    count = len(values)
    if count not in (M1_ITEM_VALUES, M1_BAG_VALUES):
        raise ItemDataError(
            f"has {count} values; a MaNGOS One item has {M1_ITEM_VALUES} and a bag {M1_BAG_VALUES}")
    is_bag = count == M1_BAG_VALUES
    out = [0] * (M2_BAG_VALUES if is_bag else M2_ITEM_VALUES)

    out[:SHARED_HEAD] = values[:SHARED_HEAD]
    notes = _move_enchants(values, out, M1_ENCHANT_SLOTS, M1_TO_M2_ENCHANT_SLOT,
                           M1_ENCHANT_START, M2_ENCHANT_START, "MaNGOS Two")
    out[M2_PROPERTY_SEED:M2_PROPERTY_SEED + 2] = values[M1_TAIL_START:M1_TAIL_START + 2]
    out[M2_DURABILITY:M2_DURABILITY + 2] = values[M1_TAIL_START + 3:M1_TAIL_START + 5]

    if is_bag:
        out[M2_BAG_NUM_SLOTS] = values[M1_BAG_NUM_SLOTS]           # CONTAINER_FIELD_NUM_SLOTS
        out[M2_BAG_NUM_SLOTS + 1] = values[M1_BAG_NUM_SLOTS + 1]   # CONTAINER_ALIGN_PAD
        # slot GUIDs stay 0, as for M0 -> M1: the bag is refilled from character_inventory
    return out, notes


def signed(value: int) -> int:
    """An int32 field stored as its uint32 value (random suffix ids are negative)."""
    return value - (1 << 32) if value >= 1 << 31 else value


def convert_m2_to_m3(values: List[int]) -> Tuple[List[int], List[str]]:
    """Return the M3 values for an M2 item or bag, plus notes about anything not carried over.

    OBJECT_FIELD_DATA (new in the object header) starts at 0, as the core never stores
    anything there for an item.
    """
    count = len(values)
    if count not in (M2_ITEM_VALUES, M2_BAG_VALUES):
        raise ItemDataError(
            f"has {count} values; a MaNGOS Two item has {M2_ITEM_VALUES} and a bag {M2_BAG_VALUES}")
    is_bag = count == M2_BAG_VALUES
    out = [0] * (M3_BAG_VALUES if is_bag else M3_ITEM_VALUES)

    out[0:2] = values[0:2]                                          # OBJECT_FIELD_GUID
    out[4:M3_OBJECT_END] = values[2:6]                              # TYPE, ENTRY, SCALE_X, PADDING
    out[M3_OBJECT_END:M3_ENCHANT_START] = values[6:M2_ENCHANT_START]  # owner .. ITEM_FIELD_FLAGS
    slots = (M2_TO_M3_RANDOM_PROPERTY_SLOT if signed(values[M2_RANDOM_PROPERTIES_ID]) > 0
             else M2_TO_M3_ENCHANT_SLOT)
    notes = _move_enchants(values, out, M2_ENCHANT_SLOTS, slots, M2_ENCHANT_START, M3_ENCHANT_START, "MaNGOS Three")
    out[M3_PROPERTY_SEED:M3_PROPERTY_SEED + M3_TAIL_VALUES] = values[M2_PROPERTY_SEED:M2_PROPERTY_SEED + M3_TAIL_VALUES]

    if is_bag:
        out[M3_BAG_NUM_SLOTS] = values[M2_BAG_NUM_SLOTS]           # CONTAINER_FIELD_NUM_SLOTS
        out[M3_BAG_NUM_SLOTS + 1] = values[M2_BAG_NUM_SLOTS + 1]   # CONTAINER_ALIGN_PAD
        # slot GUIDs stay 0: the bag is refilled from character_inventory
    return out, notes


def convert_m3_to_m4(values: List[int]) -> Tuple[List[int], List[str]]:
    """Return the M4 values for an M3 item or bag, plus notes about anything not carried over.

    OBJECT_FIELD_DYNAMICFLAGS takes the place of the header's padding, ITEM_FIELD_MODIFIERS_MASK
    (reforging and transmogrification in 5.x) starts at 0, and a bag's slot guids now come
    before its slot count.  Enchantment slots 13 and 14 cannot be stored (see
    M3_TO_M4_ENCHANT_SLOT): an "of the Bear" item keeps two of its three stats there.
    """
    count = len(values)
    if count not in (M3_ITEM_VALUES, M3_BAG_VALUES):
        raise ItemDataError(
            f"has {count} values; a MaNGOS Three item has {M3_ITEM_VALUES} and a bag {M3_BAG_VALUES}")
    is_bag = count == M3_BAG_VALUES
    out = [0] * (M4_BAG_VALUES if is_bag else M4_ITEM_VALUES)

    out[0:6] = values[0:6]                                          # GUID, DATA, TYPE, ENTRY
    out[7] = values[6]                                              # SCALE_X (DYNAMICFLAGS 6 stays 0)
    out[M3_OBJECT_END:M4_ENCHANT_START] = values[M3_OBJECT_END:M3_ENCHANT_START]  # owner .. flags
    if _move_enchants(values, out, M3_ENCHANT_SLOTS, M3_TO_M4_ENCHANT_SLOT,
                      M3_ENCHANT_START, M4_ENCHANT_START, "MaNGOS Four"):
        notes = ["random property enchantment in slot 13 or 14 left out: MaNGOS Four stores only 13 slots"]
    else:
        notes = []
    out[M4_PROPERTY_SEED:M4_PROPERTY_SEED + M3_TAIL_VALUES] = values[M3_PROPERTY_SEED:M3_PROPERTY_SEED + M3_TAIL_VALUES]

    if is_bag:
        out[M4_BAG_NUM_SLOTS] = values[M3_BAG_NUM_SLOTS]           # CONTAINER_FIELD_NUM_SLOTS
        # slot GUIDs (69-140) stay 0: the bag is refilled from character_inventory
    return out, notes


#: converter from each core's layout to the next one's
CONVERTERS = {0: convert_m0_to_m1, 1: convert_m1_to_m2, 2: convert_m2_to_m3, 3: convert_m3_to_m4}
