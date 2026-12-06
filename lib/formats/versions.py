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

    @property
    def label(self) -> str:
        return f"M{self.version} ({self.name}, {self.client})"


CORES: Dict[int, Core] = {
    0: Core(0, "MaNGOS Zero", "1.12.1", 48, 106, 64, 8, 0, frozenset({0, 1})),
    1: Core(1, "MaNGOS One", "2.4.3", 60, 134, 128, 16, 2, frozenset({0, 1, 530})),
    2: Core(2, "MaNGOS Two", "3.3.5a", 64, 138, 128, 14, 6, frozenset({0, 1, 530, 571}), True),
    3: Core(3, "MaNGOS Three", "4.3.4", 74, 148, 156, None, 8, None),
    4: Core(4, "MaNGOS Four", "5.4.8", 69, 142, 200, None, 8, None),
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

# Races (ChrRaces.dbc ids)
ALLIANCE_RACES = frozenset({1, 3, 4, 7, 11})   # Human, Dwarf, Night Elf, Gnome, Draenei
HORDE_RACES = frozenset({2, 5, 6, 8, 10})      # Orc, Undead, Tauren, Troll, Blood Elf
