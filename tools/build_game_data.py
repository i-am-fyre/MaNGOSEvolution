"""Rebuild the game data in lib/data from the client DBC files of two cores.

    python tools/build_game_data.py --dbc 0=E:/m0server/data/dbc --dbc 1=E:/m1server/dbc --dbc 2=E:/m2server/dbc

Writes:
    lib/data/talent_trees.json   every talent of each core: tree, tier, rank spells, prerequisite,
                                 the spells a talent rank teaches, and the trainer ranks that
                                 follow a talent ability (Mortal Strike rank 1 -> ranks 2, 3, ...)
    lib/data/spell_changes.json  spells of the older core that the newer one no longer has, and
                                 the surviving rank for spell ranks that were merged
    lib/data/client_items.json   item ids the newer client knows (Item.dbc)
    lib/data/client_skills.json  skill line ids each client knows (SkillLine.dbc)

Field positions come from src/game/Server/DBCfmt.h and DBCStructure.h of each core.
"""
from __future__ import annotations

import argparse
import json
import re
import struct
from pathlib import Path
from typing import Dict, List, Tuple

DATA = Path(__file__).resolve().parent.parent / "lib" / "data"

# Field positions per core version
LAYOUT = {
    0: {"client": "1.12.1", "tab_class": 12, "spell_effect": 61, "spell_trigger": 109,
        "spell_name": 120, "spell_rank": 129},
    1: {"client": "2.4.3", "tab_class": 20, "spell_effect": 65, "spell_trigger": 116,
        "spell_name": 127, "spell_rank": 144},
    2: {"client": "3.3.5a", "tab_class": 20, "spell_effect": 71, "spell_trigger": 116,
        "spell_name": 136, "spell_rank": 153},
}
TALENT_TAB, TALENT_TIER, TALENT_RANKS, TALENT_PREREQ, TALENT_PREREQ_RANK = 1, 2, slice(4, 9), 13, 16
SLA_SKILL, SLA_SPELL, SLA_NEXT_RANK = 1, 2, 8      # SkillLineAbility: skill, spell, SupercededBySpell
SPELL_EFFECT_LEARN_SPELL = 36


def read_dbc(path: Path) -> Tuple[Dict[int, tuple], bytes]:
    raw = path.read_bytes()
    magic, count, fields, size, _ = struct.unpack_from("<4s4I", raw)
    if magic != b"WDBC" or size != fields * 4:
        raise ValueError(f"{path} is not a DBC file with 4-byte fields")
    rows = {}
    for i in range(count):
        row = struct.unpack_from(f"<{fields}I", raw, 20 + i * size)
        rows[row[0]] = row
    return rows, raw[20 + count * size:]


def text(strings: bytes, offset: int) -> str:
    return strings[offset:strings.index(b"\0", offset)].decode("utf-8", "replace")


def ranges(ids) -> List[List[int]]:
    out: List[List[int]] = []
    for value in sorted(ids):
        if out and value == out[-1][1] + 1:
            out[-1][1] = value
        else:
            out.append([value, value])
    return out


def talent_tree(folder: Path, version: int, spells: Dict[int, tuple], strings: bytes) -> dict:
    lay = LAYOUT[version]
    tabs, _ = read_dbc(folder / "TalentTab.dbc")
    talents, _ = read_dbc(folder / "Talent.dbc")
    tab_class = {}
    for tab, row in tabs.items():
        mask = row[lay["tab_class"]]
        if mask and mask & (mask - 1) == 0:          # exactly one class
            tab_class[tab] = mask.bit_length()
    tree, teaches = {}, {}
    for tid, row in sorted(talents.items()):
        if row[TALENT_TAB] not in tab_class:
            continue
        ranks = [s for s in row[TALENT_RANKS] if s]
        tree[str(tid)] = [row[TALENT_TAB], row[TALENT_TIER], ranks, row[TALENT_PREREQ], row[TALENT_PREREQ_RANK]]
        for spell in ranks:
            data = spells.get(spell)
            if not data:
                continue
            taught = [data[lay["spell_trigger"] + i] for i in range(3)
                      if data[lay["spell_effect"] + i] == SPELL_EFFECT_LEARN_SPELL and data[lay["spell_trigger"] + i]]
            if taught:
                teaches[str(spell)] = taught
    talent_spells = {spell for talent in tree.values() for spell in talent[2]}
    taught_spells = {spell for taught in teaches.values() for spell in taught}
    return {"tabs": {str(t): c for t, c in sorted(tab_class.items())}, "talents": tree, "teaches": teaches,
            "higher_ranks": higher_ranks(folder, version, spells, strings, talent_spells, taught_spells)}


def higher_ranks(folder: Path, version: int, spells: Dict[int, tuple], strings: bytes,
                 talent_spells, taught_spells) -> Dict[str, List[int]]:
    """Talent rank spell or spell a talent teaches -> the trainer ranks that follow it.

    A trainer only offers those ranks to characters who have the talent (Mortal Strike rank 2
    and up, Mangle (Bear) rank 2 and up).  Ranks are found two ways, as the client links only
    some of them: the SupercededBySpell chain of SkillLineAbility, and the spells with the same
    name in the same skill line and a higher "Rank N".
    """
    lay = LAYOUT[version]
    abilities, _ = read_dbc(folder / "SkillLineAbility.dbc")
    next_rank = {row[SLA_SPELL]: row[SLA_NEXT_RANK] for row in abilities.values() if row[SLA_NEXT_RANK]}
    groups: Dict[tuple, Dict[int, int]] = {}
    for row in abilities.values():
        data = spells.get(row[SLA_SPELL])
        if data:
            name = text(strings, data[lay["spell_name"]])
            match = re.fullmatch(r"Rank (\d+)", text(strings, data[lay["spell_rank"]]))
            if match:
                groups.setdefault((row[SLA_SKILL], name), {})[row[SLA_SPELL]] = int(match.group(1))
    result = {}
    for spell in sorted(talent_spells | taught_spells):
        found = set()
        rank = next_rank.get(spell)
        while rank and rank not in talent_spells and rank not in found:
            found.add(rank)
            rank = next_rank.get(rank)
        for members in groups.values():
            if spell in members:
                found.update(s for s, r in members.items() if r > members[spell] and s not in talent_spells)
        if found:
            result[str(spell)] = sorted(found)
    return result


def merged_ranks(folder: Path, version: int, old: Dict[int, tuple], strings: bytes, new: Dict[int, tuple]):
    """Ranks of a trainable spell that the newer core dropped -> the highest lower rank it kept.

    The 1.12 client does not link ranks in SkillLineAbility, so ranks are grouped by skill line
    and spell name and ordered by their "Rank N" text (e.g. Scorpid Sting 14275 -> 3043).
    """
    lay = LAYOUT[version]
    abilities, _ = read_dbc(folder / "SkillLineAbility.dbc")
    groups: Dict[tuple, Dict[int, int]] = {}
    for row in abilities.values():
        spell = row[SLA_SPELL]
        if spell not in old:
            continue
        name = text(strings, old[spell][lay["spell_name"]])
        match = re.fullmatch(r"Rank (\d+)", text(strings, old[spell][lay["spell_rank"]]))
        groups.setdefault((row[SLA_SKILL], name), {})[spell] = int(match.group(1)) if match else 0
    result = {}
    for members in groups.values():
        order = sorted(members, key=lambda s: (members[s], s))
        for index, spell in enumerate(order):
            if spell in new:
                continue
            kept = [s for s in order[:index] if s in new and members[s] < members[spell]]
            if kept:
                result[str(spell)] = kept[-1]
    return dict(sorted(result.items(), key=lambda kv: int(kv[0])))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dbc", action="append", required=True, metavar="VERSION=FOLDER",
                        help="DBC folder of a core (the server's dbc folder), e.g. 0=.../dbc")
    args = parser.parse_args()
    folders = {int(k): Path(v) for k, _, v in (item.partition("=") for item in args.dbc)}

    spells = {v: read_dbc(f / "Spell.dbc") for v, f in folders.items()}
    trees = {str(v): talent_tree(f, v, *spells[v]) for v, f in sorted(folders.items())}
    write("talent_trees.json", {
        "_about": "Talent trees per core version: tabs (talent tree id -> class id); talents (talent id -> "
                  "[tree, tier, rank spell ids, prerequisite talent, prerequisite rank index]); teaches (talent "
                  "rank spell -> spells it teaches through a Learn Spell effect); higher_ranks (talent rank spell "
                  "-> the trainer ranks that follow it, from SkillLineAbility).",
        "_source": {str(v): f"client {LAYOUT[v]['client']} DBC files (Talent, TalentTab, Spell, SkillLineAbility)"
                    for v in folders},
        "versions": trees,
    })

    changes, items = {}, {}
    for v in sorted(folders):
        if v + 1 not in folders:
            continue
        old, strings = spells[v]
        new = spells[v + 1][0]
        new_strings = spells[v + 1][1]
        old_name, new_name = LAYOUT[v]["spell_name"], LAYOUT[v + 1]["spell_name"]
        changes[f"{v}-{v + 1}"] = {
            "removed": ranges(set(old) - set(new)),
            "merged_ranks": merged_ranks(folders[v], v, old, strings, new),
            "renamed": ranges(s for s in old if s in new and text(strings, old[s][old_name])
                              != text(new_strings, new[s][new_name])),
        }
        items[str(v + 1)] = ranges(read_dbc(folders[v + 1] / "Item.dbc")[0])
    if changes:
        write("spell_changes.json", {
            "_about": "Per version step: removed = spell id ranges of the older client that the newer client does "
                      "not have; merged_ranks = dropped spell rank -> the highest lower rank the newer client kept; "
                      "renamed = spell id ranges both clients have under a different name (often an id reused "
                      "for another spell).",
            "_source": {k: f"client {LAYOUT[int(k[0])]['client']} and {LAYOUT[int(k[-1])]['client']} Spell.dbc, "
                           f"{LAYOUT[int(k[0])]['client']} SkillLineAbility.dbc" for k in changes},
            "steps": changes,
        })
        write("client_items.json", {
            "_about": "Item id ranges each client knows (Item.dbc). An item the client does not know shows no "
                      "model when equipped.",
            "_source": {k: f"client {LAYOUT[int(k)]['client']} Item.dbc" for k in items},
            "versions": items,
        })
    write("client_skills.json", {
        "_about": "Skill line id ranges each client knows (SkillLine.dbc). A core skips a skill its client does "
                  "not have and logs an error every time the character loads.",
        "_source": {str(v): f"client {LAYOUT[v]['client']} SkillLine.dbc" for v in sorted(folders)},
        "versions": {str(v): ranges(read_dbc(f / "SkillLine.dbc")[0]) for v, f in sorted(folders.items())},
    })


def write(name: str, data: dict) -> None:
    path = DATA / name
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(data, handle, separators=(",", ":"))
        handle.write("\n")
    print(f"wrote {path} ({path.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
