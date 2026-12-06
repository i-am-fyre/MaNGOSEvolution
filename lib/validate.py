"""Checks around a migration: which core a database belongs to, and whether the result is sound."""
from __future__ import annotations

from typing import Dict, List, Optional

from .db import Schema, count_rows, q, query
from .formats import packed
from .formats.versions import CORES
from .report import Problem


def detect_character_version(schema: Schema) -> Optional[int]:
    """Which MaNGOS core a character database belongs to, judged by its columns."""
    chars = {c.name for c in schema.get("characters", [])}
    if not chars:
        return None
    if "honor_highest_rank" in chars:
        return 0
    if "primary_trees" in chars:
        members = {c.name for c in schema.get("group_member", [])}
        return 3 if "roles" in members else 4
    if "specCount" in chars:
        return 2
    if "arenaPoints" in chars:
        return 1
    return None


def describe_version(version: Optional[int]) -> str:
    return CORES[version].label if version in CORES else "an unknown MaNGOS version"


def check_world_database(conn, world_db: str, version: int) -> List[Problem]:
    names = {row[0] for row in query(
        conn, "SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA = %s", (world_db,))}
    missing = [t for t in ("item_template", "quest_template") if t not in names]
    if missing:
        return [Problem("error", f"`{world_db}` is not a MaNGOS world database (missing {', '.join(missing)}). "
                                 f"Give the world database of {CORES[version].label}.")]
    return []


# Parent/child links in every core's character database: (name, child, column, parent, column, filter)
RELATIONS = [
    ("inventory item -> item_instance", "character_inventory", "item", "item_instance", "guid", None),
    ("inventory bag -> item_instance", "character_inventory", "bag", "item_instance", "guid", "c.`bag` <> 0"),
    ("inventory -> characters", "character_inventory", "guid", "characters", "guid", None),
    ("mail_items -> mail", "mail_items", "mail_id", "mail", "id", None),
    ("mail_items -> item_instance", "mail_items", "item_guid", "item_instance", "guid", None),
    ("auction -> item_instance", "auction", "itemguid", "item_instance", "guid", None),
    ("character_gifts -> item_instance", "character_gifts", "item_guid", "item_instance", "guid", None),
    ("guild_member -> guild", "guild_member", "guildid", "guild", "guildid", None),
    ("guild_member -> characters", "guild_member", "guid", "characters", "guid", None),
    ("character_pet -> characters", "character_pet", "owner", "characters", "guid", None),
    ("character_spell -> characters", "character_spell", "guid", "characters", "guid", None),
    ("character_queststatus -> characters", "character_queststatus", "guid", "characters", "guid", None),
]


def orphans(conn, database: str, schema: Schema, relation) -> Optional[int]:
    _, child, ccol, parent, pcol, extra = relation
    cols = {t: {c.name for c in cs} for t, cs in schema.items()}
    if ccol not in cols.get(child, ()) or pcol not in cols.get(parent, ()):
        return None
    where = f"p.{q(pcol)} IS NULL" + (f" AND {extra}" if extra else "")
    sql = (f"SELECT COUNT(*) FROM {q(database)}.{q(child)} c LEFT JOIN {q(database)}.{q(parent)} p "
           f"ON p.{q(pcol)} = c.{q(ccol)} WHERE {where}")
    return int(query(conn, sql)[0][0])


def postflight(ctx, target_version: int, expected_orphans: Dict[str, int]) -> List[Problem]:
    """Check the migrated database; ``ctx`` is the engine Context after the copy."""
    problems: List[Problem] = []
    core = CORES[target_version]
    report = ctx.report

    # every item must have exactly the length the target core accepts
    bad = 0
    sample = []
    cur = ctx.target.cursor(buffered=False)
    cur.execute(f"SELECT guid, data FROM {ctx.dst('item_instance')}")
    for guid, data in cur:
        if len(packed.parse(data)) not in (core.item_values, core.bag_values):
            bad += 1
            if len(sample) < 5:
                sample.append(guid)
    cur.close()
    if bad:
        problems.append(Problem("error", f"{bad} items do not have {core.item_values} (item) or "
                                         f"{core.bag_values} (bag) values, e.g. guid {sample}"))

    # no item may sit at an inventory slot the target core neither loads nor mails
    lost = int(query(ctx.target, f"SELECT COUNT(*) FROM {ctx.dst('character_inventory')} "
                                 "WHERE bag = 0 AND slot >= %s", (core.player_slot_end,))[0][0])
    if lost:
        problems.append(Problem("error", f"{lost} items are at an inventory slot {core.name} does not have "
                                         f"({core.player_slot_end} or higher)"))

    # no new broken links between tables
    for relation in RELATIONS:
        name = relation[0]
        after = orphans(ctx.target, ctx.target_db, ctx.target_schema, relation)
        if after is None:
            continue
        before = orphans(ctx.source, ctx.source_db, ctx.source_schema, relation) or 0
        allowed = before + expected_orphans.get(name, 0)
        if after > allowed:
            problems.append(Problem("error", f"{after - allowed} new broken links: {name}"))
        elif after:
            carried = min(after, before)
            why = [f"{carried} already in the source"] if carried else []
            if after > carried:
                why.append(f"{after - carried} expected")
            problems.append(Problem("info", f"{after} rows without parent ({name}): {', '.join(why)}"))

    # row counts in the target match what the engine wrote
    for name, result in report.tables.items():
        if result.written or result.added:
            actual = count_rows(ctx.target, ctx.target_db, name)
            if actual != result.written + result.added:
                problems.append(Problem("error", f"`{name}` has {actual} rows, expected "
                                                 f"{result.written + result.added}"))
    return problems
