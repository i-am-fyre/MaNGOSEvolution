"""Facts about each MaNGOS core that the migration depends on.

Every number was read from the core's own source code (github.com/mangos<zero..four>/server);
the file it comes from is named next to each field so it can be re-checked when a core changes.
``None`` means "not needed yet and not verified": fill it in when that migration step is written.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, FrozenSet, Optional


@dataclass(frozen=True)
class Core:
    version: int
    name: str
    client: str
    #: values in item_instance.data for a plain item (ITEM_END, src/game/Object/UpdateFields.h)
    item_values: int
    #: values in item_instance.data for a bag (CONTAINER_END, src/game/Object/UpdateFields.h)
    bag_values: int
    #: values in characters.exploredZones (PLAYER_EXPLORED_ZONES_SIZE, src/game/Object/Player.h)
    explored_zones: int
    #: values in characters.taximask (TaxiMaskSize, src/game/Server/DBCStructure.h)
    taxi_mask: Optional[int]
    #: values in characters.knownTitles, 0 when the core has no titles (src/game/Object/PlayerLoad.cpp)
    known_titles: int
    #: maps that are neither instances nor battlegrounds
    open_world_maps: Optional[FrozenSet[int]]
    #: item_template.stackable of 0 or less means "no limit" (ItemPrototype::GetMaxStackSize,
    #: src/game/Object/ItemPrototype.h); older cores take the number as it is
    unlimited_stacks_below_one: bool = False
    #: positions in item_instance.data of the item template id, the owner guid (low part), the
    #: stack count and ITEM_FIELD_FLAGS (src/game/Object/UpdateFields.h); 4.x added
    #: OBJECT_FIELD_DATA to the object header, which moved everything after it by two
    item_entry: int = 3
    item_owner: int = 6
    item_stack: int = 14
    item_flags: int = 21
    #: character_inventory slots directly on the character end here (PLAYER_SLOT_END,
    #: src/game/Object/Player.h); the core neither loads nor mails an item at a higher slot
    player_slot_end: int = 118
    #: characters.taximask holds one byte per value (PlayerTaxi::LoadTaxiMask, 4.x on)
    #: instead of 32-bit words
    taxi_mask_bytes: bool = False

    @property
    def label(self) -> str:
        return f"M{self.version} ({self.name}, {self.client})"


#: Maps of MaNGOS Three that are neither instances nor battlegrounds (Map.dbc InstanceType 0
#: of the 4.3.4 client): the old continents plus Gilneas, Kezan and the Lost Isles, Deepholm,
#: Tol Barad, the Maelstrom, the transports and the phased copies of starting zones.
M3_OPEN_WORLD = frozenset({
    0, 1, 13, 25, 35, 37, 42, 369, 449, 450, 451, 530, 571, 573, 582, 584, 586, 587, 588, 589, 590, 591,
    592, 593, 594, 596, 597, 605, 606, 609, 610, 612, 613, 614, 620, 621, 622, 623, 638, 641, 642, 646,
    647, 648, 651, 654, 655, 656, 659, 660, 661, 662, 672, 673, 674, 712, 713, 718, 719, 723, 730, 731,
    732, 736, 738, 739, 740, 741, 742, 743, 746, 747, 748, 749, 750, 751, 752, 753, 759, 760, 762, 763,
    764, 765, 766, 767, 861, 974, 980})

CORES: Dict[int, Core] = {
    0: Core(0, "MaNGOS Zero", "1.12.1", 48, 106, 64, 8, 0, frozenset({0, 1})),
    1: Core(1, "MaNGOS One", "2.4.3", 60, 134, 128, 16, 2, frozenset({0, 1, 530})),
    2: Core(2, "MaNGOS Two", "3.3.5a", 64, 138, 128, 14, 6, frozenset({0, 1, 530, 571}), True,
            player_slot_end=150),
    3: Core(3, "MaNGOS Three", "4.3.4", 74, 148, 156, 114, 8, M3_OPEN_WORLD, True,
            item_entry=5, item_owner=8, item_stack=16, item_flags=23, player_slot_end=86, taxi_mask_bytes=True),
    4: Core(4, "MaNGOS Four", "5.4.8", 69, 142, 200, 162, 8, None, True,
            item_entry=5, item_owner=8, item_stack=16, item_flags=23, player_slot_end=86, taxi_mask_bytes=True),
}

#: GitHub repositories with each core's official database (setup scripts and updates).
DATABASE_REPOS: Dict[int, str] = {
    0: "https://github.com/mangoszero/database",
    1: "https://github.com/mangosone/database",
    2: "https://github.com/mangostwo/database",
    3: "https://github.com/mangosthree/database",
    4: "https://github.com/mangosfour/database",
}

# characters.at_login flags (AtLoginFlags, src/game/Object/Player.h; same values in every core)
AT_LOGIN_RESET_TALENTS = 0x04
AT_LOGIN_RESET_PET_TALENTS = 0x10

# Races (ChrRaces.dbc ids)
ALLIANCE_RACES = frozenset({1, 3, 4, 7, 11})   # Human, Dwarf, Night Elf, Gnome, Draenei
HORDE_RACES = frozenset({2, 5, 6, 8, 10})      # Orc, Undead, Tauren, Troll, Blood Elf
