"""Rebuild the game data in lib/data from the client DBC files of the cores.

    python tools/build_game_data.py --dbc 0=E:/m0server/data/dbc --dbc 1=E:/m1server/dbc \
        --dbc 2=E:/m2server/dbc --dbc 3=E:/m3server/data/dbc --dbc 4=E:/m4server/data/dbc

Writes:
    lib/data/talent_trees.json   every talent of each core: tree, tier, rank spells, prerequisite,
                                 the spells a talent rank teaches, and the trainer ranks that
                                 follow a talent ability (Mortal Strike rank 1 -> ranks 2, 3, ...);
                                 plus the hunter pet talent spells (3.3.5a and 4.3.4).  5.4.8 has
                                 no entry: MaNGOS Four does not load talents yet
    lib/data/spell_changes.json  spells of the older core that the newer one no longer has, and
                                 the surviving rank for spell ranks that were merged
    lib/data/client_items.json   item ids the newer client knows (Item.dbc, Item.db2 from 4.3.4)
    lib/data/client_skills.json  skill line ids each client knows (SkillLine.dbc)
    lib/data/client_currencies.json  currencies of the 4.3.4 and 5.4.8 clients (CurrencyTypes.dbc):
                                 name, total cap, weekly cap, flags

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

# Field positions per core version.  talent = (tab, tier, rank spells, prerequisite talent,
# prerequisite rank) in Talent.dbc; tab_class and tab_pet = class and pet talent masks in
# TalentTab.dbc; spell effects are in Spell.dbc (effect type and trigger spell of effect 1 of 3)
# up to 3.3.5a, and in their own SpellEffect.dbc rows from 4.3.4 on.
LAYOUT = {
    0: {"client": "1.12.1", "tab_class": 12, "spell_effect": 61, "spell_trigger": 109,
        "spell_name": 120, "spell_rank": 129, "talent": (1, 2, slice(4, 9), 13, 16)},
    1: {"client": "2.4.3", "tab_class": 20, "spell_effect": 65, "spell_trigger": 116,
        "spell_name": 127, "spell_rank": 144, "talent": (1, 2, slice(4, 9), 13, 16)},
    2: {"client": "3.3.5a", "tab_class": 20, "tab_pet": 21, "spell_effect": 71, "spell_trigger": 116,
        "spell_name": 136, "spell_rank": 153, "talent": (1, 2, slice(4, 9), 13, 16)},
    # DBCfmt.h of MaNGOS Three: SpellEntryfmt, SpellEffectEntryfmt, TalentEntryfmt, TalentTabEntryfmt
    3: {"client": "4.3.4", "currency": (2, 7, 8, 9), "tab_class": 3, "tab_pet": 4, "spell_name": 21, "spell_rank": 22,
        "talent": (1, 2, slice(4, 9), 9, 12), "effect_file": ("SpellEffect.dbc", 1, 21, 24),
        "item_file": "Item.db2"},
    # MaNGOS Four: SpellEntryfmt "nssxx..." (name 1, subtext 2); it loads no talents
    4: {"client": "5.4.8", "currency": (2, 7, 8, 9), "spell_name": 1, "spell_rank": 2, "item_file": "Item.db2"},
}
SLA_SKILL, SLA_SPELL, SLA_NEXT_RANK = 1, 2, 8      # SkillLineAbility: skill, spell, SupercededBySpell (1.12-4.3.4)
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


def read_ids(path: Path) -> List[int]:
    """Record ids of a DBC file, or of a WDB2 file (the .db2 files of 4.x and 5.x clients)."""
    raw = path.read_bytes()
    if raw[:4] == b"WDBC":
        return list(read_dbc(path)[0])
    if raw[:4] != b"WDB2":
        raise ValueError(f"{path} is neither a DBC nor a WDB2 file")
    _, count, _, size, _, _, build, _, min_id, max_id, _, _ = struct.unpack_from("<4s11I", raw)
    offset = 48
    if max_id and build > 12880:          # an id index and string lengths follow the header
        offset += (max_id - min_id + 1) * 6
    return [struct.unpack_from("<I", raw, offset + i * size)[0] for i in range(count)]


def spell_teaches(folder: Path, version: int, spells: Dict[int, tuple]) -> Dict[int, List[int]]:
    """Spell -> the spells its Learn Spell effects teach."""
    lay = LAYOUT[version]
    result: Dict[int, List[int]] = {}
    if "effect_file" in lay:
        name, effect, trigger, spell = lay["effect_file"]
        rows, _ = read_dbc(folder / name)
        for row in rows.values():
            if row[effect] == SPELL_EFFECT_LEARN_SPELL and row[trigger]:
                result.setdefault(row[spell], []).append(row[trigger])
        return result
    for spell, data in spells.items():
        taught = [data[lay["spell_trigger"] + i] for i in range(3)
                  if data[lay["spell_effect"] + i] == SPELL_EFFECT_LEARN_SPELL and data[lay["spell_trigger"] + i]]
        if taught:
            result[spell] = taught
    return result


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
    tab_field, tier_field, rank_fields, prereq_field, prereq_rank_field = lay["talent"]
    tabs, _ = read_dbc(folder / "TalentTab.dbc")
    talents, _ = read_dbc(folder / "Talent.dbc")
    tab_class, pet_tabs = {}, set()
    for tab, row in tabs.items():
        mask = row[lay["tab_class"]]
        if mask and mask & (mask - 1) == 0:          # exactly one class
            tab_class[tab] = mask.bit_length()
        elif not mask and "tab_pet" in lay and row[lay["tab_pet"]]:
            pet_tabs.add(tab)
    learn = spell_teaches(folder, version, spells)
    tree, teaches, pet_talents = {}, {}, set()
    for tid, row in sorted(talents.items()):
        ranks = [s for s in row[rank_fields] if s]
        if row[tab_field] in pet_tabs:
            pet_talents.update(ranks)
        if row[tab_field] not in tab_class:
            continue
        tree[str(tid)] = [row[tab_field], row[tier_field], ranks, row[prereq_field], row[prereq_rank_field]]
        for spell in ranks:
            if learn.get(spell):
                teaches[str(spell)] = learn[spell]
    talent_spells = {spell for talent in tree.values() for spell in talent[2]}
    taught_spells = {spell for taught in teaches.values() for spell in taught}
    return {"tabs": {str(t): c for t, c in sorted(tab_class.items())}, "talents": tree, "teaches": teaches,
            "higher_ranks": higher_ranks(folder, version, spells, strings, talent_spells, taught_spells),
            "pet_talents": sorted(pet_talents)}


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
    trees = {str(v): talent_tree(f, v, *spells[v]) for v, f in sorted(folders.items()) if "talent" in LAYOUT[v]}
    write("talent_trees.json", {
        "_about": "Talent trees per core version: tabs (talent tree id -> class id); talents (talent id -> "
                  "[tree, tier, rank spell ids, prerequisite talent, prerequisite rank index]); teaches (talent "
                  "rank spell -> spells it teaches through a Learn Spell effect); higher_ranks (talent rank spell "
                  "-> the trainer ranks that follow it, from SkillLineAbility); pet_talents (every rank spell of the "
                  "hunter pet talent trees). MaNGOS Four (5.4.8) loads no talents, so it has no entry.",
        "_source": {v: f"client {LAYOUT[int(v)]['client']} DBC files (Talent, TalentTab, Spell"
                       f"{', SpellEffect' if 'effect_file' in LAYOUT[int(v)] else ''}, SkillLineAbility)"
                    for v in trees},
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
        items[str(v + 1)] = ranges(read_ids(folders[v + 1] / LAYOUT[v + 1].get("item_file", "Item.dbc")))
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
            "_about": "Item id ranges each client knows (Item.dbc, or Item.db2 from 4.3.4 on). An item the client "
                      "does not know shows no model when equipped.",
            "_source": {k: f"client {LAYOUT[int(k)]['client']} {LAYOUT[int(k)].get('item_file', 'Item.dbc')}"
                        for k in items},
            "versions": items,
        })
    write("client_skills.json", {
        "_about": "Skill line id ranges each client knows (SkillLine.dbc). A core skips a skill its client does "
                  "not have and logs an error every time the character loads.",
        "_source": {str(v): f"client {LAYOUT[v]['client']} SkillLine.dbc" for v in sorted(folders)},
        "versions": {str(v): ranges(read_dbc(f / "SkillLine.dbc")[0]) for v, f in sorted(folders.items())},
    })

    currencies = {}
    for v, folder in sorted(folders.items()):
        if "currency" in LAYOUT[v]:
            name, cap, week, flags = LAYOUT[v]["currency"]
            rows, strings = read_dbc(folder / "CurrencyTypes.dbc")
            currencies[str(v)] = {str(c): [text(strings, r[name]), r[cap], r[week], r[flags]]
                                  for c, r in sorted(rows.items())}
    if currencies:
        write("client_currencies.json", {
            "_about": "Currencies each client knows (CurrencyTypes.dbc): id -> [name, total cap, weekly cap, flags]. "
                      "Caps of currencies with flag 0x08 (CURRENCY_FLAG_HAS_PRECISION) count hundredths, as the "
                      "core stores them.",
            "_source": {k: f"client {LAYOUT[int(k)]['client']} CurrencyTypes.dbc" for k in currencies},
            "versions": currencies,
        })


def write(name: str, data: dict) -> None:
    path = DATA / name
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(data, handle, separators=(",", ":"))
        handle.write("\n")
    print(f"wrote {path} ({path.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
