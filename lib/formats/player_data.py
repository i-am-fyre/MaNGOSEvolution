"""Character-level conversions: honor ranks, titles, talents, spells and items.

The game data in lib/data comes from the client DBC files of each core
(tools/build_game_data.py rebuilds it).
"""
from __future__ import annotations

import json
from bisect import bisect_right
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Dict, FrozenSet, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from . import packed
from .versions import ALLIANCE_RACES, HORDE_RACES

#: Ranks 1-4 in characters.honor_highest_rank are the dishonorable ranks; positive
#: ranks are stored as visual rank + 4 (NEGATIVE_HONOR_RANK_COUNT and
#: MaNGOS::Honor::CalculateRankInfo, mangoszero/server src/game/Object/Player.h, Formulas.h).
NEGATIVE_HONOR_RANK_COUNT = 4
MAX_VISUAL_RANK = 14

#: CharTitles.dbc: title ids 1-14 are the Alliance ranks (Private .. Grand Marshal) and
#: 15-28 the Horde ranks (Scout .. High Warlord); for these the bit index equals the id.
HORDE_TITLE_OFFSET = 14

GAME_DATA = Path(__file__).resolve().parent.parent / "data"

#: talent points needed in a tree per tier (Player::LearnTalent: TierID * 5)
POINTS_PER_TIER = 5
#: a character earns one talent point per level from level 10 (Player::CalculateTalentsPoints)
FIRST_TALENT_LEVEL = 10


def pvp_rank_titles(highest_rank: int, race: int, all_ranks: bool = True) -> List[int]:
    """Title ids earned by a vanilla character's highest PvP rank.

    With ``all_ranks`` every rank up to the highest is granted (each was reached on the
    way up); otherwise only the highest one.
    """
    visual = min(int(highest_rank) - NEGATIVE_HONOR_RANK_COUNT, MAX_VISUAL_RANK)
    if visual < 1:
        return []
    if race in ALLIANCE_RACES:
        offset = 0
    elif race in HORDE_RACES:
        offset = HORDE_TITLE_OFFSET
    else:
        raise ValueError(f"race {race} is neither Alliance nor Horde")
    ranks = range(1, visual + 1) if all_ranks else (visual,)
    return [offset + rank for rank in ranks]


def known_titles(title_ids: Iterable[int], values: int) -> str:
    """Pack title ids into the characters.knownTitles bit mask (``values`` 32-bit words)."""
    words = [0] * values
    for title in title_ids:
        index, bit = divmod(int(title), 32)
        if index >= values:
            raise ValueError(f"title {title} does not fit in {values} words")
        words[index] |= 1 << bit
    return packed.dump(words)


@lru_cache(maxsize=None)
def _data(name: str) -> dict:
    with (GAME_DATA / name).open(encoding="utf-8") as handle:
        return json.load(handle)


class IdRanges:
    """Membership test over sorted, non-overlapping ``[first, last]`` id ranges."""

    def __init__(self, ranges: Sequence[Sequence[int]]):
        self._first = [int(r[0]) for r in ranges]
        self._last = [int(r[1]) for r in ranges]

    def __contains__(self, value: int) -> bool:
        index = bisect_right(self._first, value) - 1
        return index >= 0 and value <= self._last[index]


@dataclass(frozen=True)
class Talent:
    id: int
    tree: int
    tier: int
    ranks: Tuple[int, ...]          # spell id of each rank
    prereq: int                     # talent that must be learned first (0: none)
    prereq_rank: int                # ... to at least this rank (1-based)


class TalentTrees:
    """The talent trees of one core (Talent.dbc and TalentTab.dbc of its client).

    Talent.RequiredSpellID is not checked: in 1.12 and 2.4.3 only one druid talent uses it,
    for a spell every druid learns at level 8.
    """

    def __init__(self, core_version: int):
        data = _data("talent_trees.json")["versions"].get(str(core_version))
        if data is None:
            raise KeyError(f"no talent data for core {core_version}")
        self.tree_class = {int(tree): int(cls) for tree, cls in data["tabs"].items()}
        self.talents: Dict[int, Talent] = {}
        self.rank_of: Dict[int, Tuple[int, int]] = {}         # spell -> (talent id, rank)
        for tid, (tree, tier, ranks, prereq, prereq_rank) in data["talents"].items():
            talent = Talent(int(tid), tree, tier, tuple(ranks), prereq, prereq_rank + 1)
            self.talents[talent.id] = talent
            for rank, spell in enumerate(ranks, 1):
                self.rank_of[spell] = (talent.id, rank)
        self.teaches: Dict[int, Tuple[int, ...]] = {int(s): tuple(v) for s, v in data["teaches"].items()}
        #: talent rank spell or spell a talent teaches -> trainer ranks that need the talent
        self.higher_ranks: Dict[int, Tuple[int, ...]] = {
            int(s): tuple(v) for s, v in data.get("higher_ranks", {}).items()}
        #: every rank spell of the hunter pet talent trees (WotLK and later)
        self.pet_talents: FrozenSet[int] = frozenset(data.get("pet_talents", ()))

    @staticmethod
    def exists(core_version: int) -> bool:
        """Whether the core has talent data (MaNGOS Four loads no talents)."""
        return str(core_version) in _data("talent_trees.json")["versions"]

    def followers(self, spell: int) -> Set[int]:
        """Spells a character has only because of the talent rank ``spell``: the spells it
        teaches and the trainer ranks that follow it or them."""
        taught = set(self.teaches.get(spell, ()))
        result = set(taught) | set(self.higher_ranks.get(spell, ()))
        for other in taught:
            result.update(self.higher_ranks.get(other, ()))
        return result

    def class_of(self, talent_id: int) -> int:
        return self.tree_class[self.talents[talent_id].tree]

    def spells_by_class(self) -> Dict[int, FrozenSet[int]]:
        result: Dict[int, set] = {}
        for spell, (tid, _) in self.rank_of.items():
            result.setdefault(self.class_of(tid), set()).add(spell)
        return {cls: frozenset(spells) for cls, spells in result.items()}

    def learned(self, spells: Iterable[int], cls: int) -> Dict[int, int]:
        """Talents of class ``cls`` among ``spells``: talent id -> highest rank known."""
        result: Dict[int, int] = {}
        for spell in spells:
            found = self.rank_of.get(spell)
            if found and self.class_of(found[0]) == cls:
                tid, rank = found
                result[tid] = max(rank, result.get(tid, 0))
        return result

    def legal(self, learned: Dict[int, int]) -> Dict[int, int]:
        """The part of ``learned`` that obeys this core's tree rules.

        A talent in tier T needs 5 * T points in lower tiers of its tree, and its prerequisite
        talent at the required rank (Player::LearnTalent).  Talents are checked from the
        lowest tier up, so a talent that fails also takes away the points later tiers relied on.
        """
        kept: Dict[int, int] = {}
        for tid in sorted(learned, key=lambda t: (self.talents[t].tier, t)):
            talent = self.talents[tid]
            below = sum(rank for other, rank in kept.items()
                        if self.talents[other].tree == talent.tree and self.talents[other].tier < talent.tier)
            if below < talent.tier * POINTS_PER_TIER:
                continue
            if talent.prereq and kept.get(talent.prereq, 0) < talent.prereq_rank:
                continue
            kept[tid] = learned[tid]
        return kept

    def spell(self, talent_id: int, rank: int) -> int:
        return self.talents[talent_id].ranks[rank - 1]

    def carry_over(self, spells: Set[int], cls: int, level: int,
                   teaches: Mapping[int, Iterable[int]]) -> Optional["KeptTalents"]:
        """Which talents of a character from an older core survive in these trees.

        ``spells`` is what the character knows (at least its talent spells and the spells
        talents teach); ``teaches`` maps a talent rank spell to the spells it teaches in this
        core.  Returns None when nothing can be kept, or when the kept talents cost more points
        than the level gives (the core would reset them all at login anyway).
        """
        kept = self.legal(self.learned(spells, cls))
        points = sum(kept.values())
        if not kept or points > talent_points_for_level(level):
            return None
        keep = {self.spell(tid, rank) for tid, rank in kept.items()}
        known = {s for s in spells if s in self.rank_of and self.class_of(self.rank_of[s][0]) == cls}
        dropped = known - keep              # talents that do not fit, and lower ranks of kept ones
        taught_kept = {spell for s in keep for spell in teaches.get(s, ())}
        taught_dropped = {spell for s in dropped for spell in teaches.get(s, ())}
        return KeptTalents(points, frozenset(keep), frozenset(dropped | (taught_dropped - taught_kept)),
                           frozenset(taught_kept - set(spells)))


@dataclass(frozen=True)
class KeptTalents:
    points: int                 # talent points the kept talents cost
    keep: FrozenSet[int]        # talent spells kept (the highest rank of each kept talent)
    drop: FrozenSet[int]        # known talent spells that do not fit, and the spells they teach
    add: FrozenSet[int]         # spells the kept talents teach in the new core that the character lacks


def talent_points_for_level(level: int) -> int:
    return max(0, int(level) - FIRST_TALENT_LEVEL + 1)


def talent_spells(core_version: int) -> Dict[int, FrozenSet[int]]:
    """Spell ids of every talent rank in a core, by class id."""
    return TalentTrees(core_version).spells_by_class()


def talents_dropped_between(source: int, target: int) -> Dict[int, FrozenSet[int]]:
    """Talent spells of ``source`` that are not talents in ``target``, by class.

    The target core's talent reset only unlearns its own talents, so these would stay
    behind as free passives if the migration did not remove them.
    """
    old, new = talent_spells(source), talent_spells(target)
    return {cls: spells - new.get(cls, frozenset()) for cls, spells in old.items()}


@dataclass(frozen=True)
class SpellChanges:
    removed: IdRanges                  # spells of the older client the newer one does not have
    merged_ranks: Dict[int, int]       # dropped rank -> the lower rank the newer client kept
    renamed: IdRanges                  # spells both clients have under different names (ids often reused)


def spell_changes(source: int, target: int) -> SpellChanges:
    step = _data("spell_changes.json")["steps"].get(f"{source}-{target}")
    if step is None:
        raise KeyError(f"no spell data for core {source} -> {target}")
    return SpellChanges(IdRanges(step["removed"]), {int(k): v for k, v in step["merged_ranks"].items()},
                        IdRanges(step.get("renamed", [])))


def client_skills(core_version: int) -> IdRanges:
    """Skill line ids the core's client knows (its SkillLine.dbc)."""
    ranges = _data("client_skills.json")["versions"].get(str(core_version))
    if ranges is None:
        raise KeyError(f"no client skill data for core {core_version}")
    return IdRanges(ranges)


def client_items(core_version: int) -> IdRanges:
    """Item ids the core's client knows (its Item.dbc)."""
    ranges = _data("client_items.json")["versions"].get(str(core_version))
    if ranges is None:
        raise KeyError(f"no client item data for core {core_version}")
    return IdRanges(ranges)


#: CurrencyTypes.dbc flag: the core stores the amount in hundredths (CURRENCY_PRECISION 100)
CURRENCY_FLAG_HAS_PRECISION = 0x08
CURRENCY_PRECISION = 100


@dataclass(frozen=True)
class Currency:
    id: int
    name: str
    total_cap: int          # in the stored unit (hundredths for currencies with precision); 0: none
    week_cap: int
    flags: int

    @property
    def precision(self) -> int:
        """Stored units per point."""
        return CURRENCY_PRECISION if self.flags & CURRENCY_FLAG_HAS_PRECISION else 1


def client_currencies(core_version: int) -> Dict[int, Currency]:
    """The currencies of a core's client (CurrencyTypes.dbc, 4.3.4 and later)."""
    data = _data("client_currencies.json")["versions"].get(str(core_version))
    if data is None:
        raise KeyError(f"no currency data for core {core_version}")
    return {int(cid): Currency(int(cid), name, int(cap), int(week), int(flags))
            for cid, (name, cap, week, flags) in data.items()}
