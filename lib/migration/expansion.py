"""What every expansion step has in common.

Moving a realm to the next expansion means the same work each time: rewrite every item into
the new core's layout, leave out what the new world database no longer has (and tell the
owners), reset talents, move characters out of instances, and drop rows that already pointed at
nothing.  :class:`ExpansionStep` does that work; a step module (m0tom1.py, m1tom2.py, ...) adds
only what is special about its version change.

Players learn what changed from a letter in their mailbox: their talents were reset (or partly
kept, with --keep-talents) and which items no longer exist, with the sell price attached.
"""
from __future__ import annotations

import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Dict, FrozenSet, Iterable, List, NamedTuple, Optional, Sequence, Set, Tuple

from ..db import q, query
from ..engine import SKIP, Context, Rule, Step
from ..formats import item_data, packed, player_data
from ..formats.versions import AT_LOGIN_RESET_TALENTS, CORES, Core
from ..report import Problem

#: character_action.type (ActionButtonType in Object/Player.h, the same in M0-M2)
ACTION_BUTTON_SPELL = 0x00
ACTION_BUTTON_ITEM = 0x80

# Mail (WorldHandlers/Mail.h, the same in M0-M2)
MAIL_NORMAL = 0
MAIL_AUCTION = 2
MAIL_STATIONERY_GM = 61           # as the server's own .send mail and .send money commands use
MAIL_STATIONERY_AUCTION = 62
AUCTION_CANCELLED_TO_BIDDER = 4
MAIL_DAYS = 30
#: Mail without items is deleted when it expires, money included
#: (ObjectMgr::ReturnOrDeleteOldMails), so the letters wait longer for players to come back.
LETTER_DAYS = 90
LETTER_MAX_ITEMS = 30
#: items one mail can carry (MAX_MAIL_ITEMS, WorldHandlers/Mail.h of M2-M4)
MAIL_MAX_ITEMS = 12

FRESH_WORLD = "refers to spawns, events or instances of the old world database; the new realm starts fresh"
ALREADY_MISSING = "already missing in the source database"
CAME_WITH_TALENT = "comes with a talent the character no longer has (a spell it taught or a higher rank)"


class Mail(NamedTuple):
    receiver: int
    message_type: int
    stationery: int
    sender: int
    subject: str
    body: str
    money: int
    days: int
    note: str                    # for the report
    items: Tuple[Tuple[int, int], ...] = ()     # (item guid, item template) attached


@dataclass(frozen=True)
class KeptRanks:
    """Talents --keep-talents keeps for a core that stores them in character_talent."""
    points: int                 # talent points the kept talents cost
    ranks: Dict[int, int]       # talent id -> rank kept (1-based)
    add: FrozenSet[int]         # spells the kept talents teach in the new core that the character lacks


class ExpansionStep(Step):
    """One expansion step.  Subclasses set the versions and ``expansion`` and implement
    :meth:`convert_item` and :meth:`convert_character`."""

    #: the expansion players arrive in, e.g. "The Burning Crusade"
    expansion: str
    #: how the report calls a talent of the old expansion that is no longer a talent
    old_talent: str = "talent that is no longer a talent"
    #: columns the newest source database has; without them data would be lost (the source is
    #: older than the newest release of its core and must be updated first)
    required_columns: Dict[str, Tuple[str, ...]] = {"mail": ("body",)}
    #: the target core keeps talents in character_spell (M0, M1); from M2 on they are in
    #: character_talent, and the core deletes talent spells it finds in character_spell
    talents_in_spells: bool = True
    #: --keep-talents is offered (not when the talent trees were redesigned from scratch)
    offers_keep_talents: bool = True
    #: hunter pet talents are reset (the pet talent trees changed)
    resets_pet_talents: bool = False
    #: the source has a guild bank and skills the new client may lack (M1 and later)
    carries_guild_bank: bool = False
    #: the auction refund mail subject carries the auction id and count (M2 and later)
    refund_subject_has_auction_id: bool = False
    #: what the letter tells a character whose talents were reset
    talent_reset_text: str = ("The talent trees have changed, so your talents were reset. Open your talent pane "
                              "to choose them again.")

    def __init__(self):
        self.source: Core = CORES[self.source_version]
        self.target: Core = CORES[self.target_version]
        self.rules = self.shared_rules()
        if self.carries_guild_bank:
            self.rules.update(self.guild_bank_rules())
        self.rules.update(self.step_rules())

    def shared_rules(self) -> Dict[str, Rule]:
        leftover = f"not used by {self.source.name}: a copy left behind by one of its old database updates"
        lockouts = "raid and dungeon lockouts are reset"
        auras = "buffs and debuffs were tuned for the old expansion"
        return {
            "item_instance": Rule(transform=self.item_instance,
                                  converts={"data": f"{self.source.name} item layout -> {self.target.name} "
                                                    "item layout"}),
            "character_inventory": Rule(transform=self.character_inventory),
            "mail": Rule(transform=self.mail),
            "mail_items": Rule(transform=self.mail_items),
            "auction": Rule(transform=self.auction),
            "character_gifts": Rule(transform=self.character_gifts),
            "character_queststatus": Rule(transform=self.character_queststatus),
            "character_spell": Rule(transform=self.character_spell),
            "character_action": Rule(transform=self.character_action,
                                     converts={"action": f"spell ranks merged in {self.expansion} and "
                                                         "renumbered items"}),
            "pet_spell": Rule(transform=self.pet_spell),
            "corpse": Rule(transform=self.corpse),
            "creature_respawn": Rule(SKIP, FRESH_WORLD),
            "gameobject_respawn": Rule(SKIP, FRESH_WORLD),
            "game_event_status": Rule(SKIP, FRESH_WORLD),
            "instance": Rule(SKIP, FRESH_WORLD),
            "instance_reset": Rule(SKIP, FRESH_WORLD),
            "character_instance": Rule(SKIP, lockouts),
            "group_instance": Rule(SKIP, lockouts),
            "saved_variables": Rule(SKIP, FRESH_WORLD),
            "world": Rule(SKIP, FRESH_WORLD),
            "db_version": Rule(SKIP, "the new database keeps its own version"),
            "character_aura": Rule(SKIP, auras),
            "pet_aura": Rule(SKIP, auras),
            "character_spell_cooldown": Rule(SKIP, "cooldowns are reset"),
            "pet_spell_cooldown": Rule(SKIP, "cooldowns are reset"),
            "character_battleground_data": Rule(
                SKIP, "battlegrounds end with the old realm; characters inside one are moved home"),
            "item_instance_old": Rule(SKIP, leftover),
            "item_text_old": Rule(SKIP, leftover),
            "mail_old": Rule(SKIP, leftover),
        }

    def guild_bank_rules(self) -> Dict[str, Rule]:
        return {
            "guild_bank_item": Rule(transform=self.guild_bank_item),
            "guild": Rule(transform=self.guild, converts={"BankMoney": "sell price of removed guild bank items added"}),
            "character_skills": Rule(transform=self.character_skills),
        }

    def step_rules(self) -> Dict[str, Rule]:
        """Rules special to this step; they replace shared rules of the same table."""
        return {}

    # ------------------------------------------------------------------ hooks for the steps

    def convert_item(self, values: List[int]) -> Tuple[List[int], List[str]]:
        """``item_instance.data`` values in the new layout, plus notes for the report."""
        raise NotImplementedError

    def convert_character(self, row: dict, ctx: Context) -> None:
        """Rewrite the ``characters`` columns whose format changed (talents, location and the
        online flag are handled by :meth:`characters`)."""

    def check_source(self, ctx: Context) -> List[Problem]:
        """Step-specific pre-flight checks and preparation (runs before the item scan)."""
        return []

    def prepare_step(self, ctx: Context) -> List[Problem]:
        """Step-specific preparation that needs the item scan (runs last)."""
        return []

    def inspect_item(self, ctx: Context, guid: int, values: List[int]) -> None:
        """Called for every valid source item during the scan."""

    def plan_items(self, ctx: Context) -> List[Problem]:
        """Called after the item scan, before bag contents and mail are counted.  A step can add
        items to ``removed_items`` here, and must add items it moves out of their bag to
        ``moved_items``."""
        return []

    def adjust_item(self, ctx: Context, row: dict, values: List[int]) -> None:
        """Last changes to a converted item (``values`` is the new layout) before it is written."""

    def letter_money(self, ctx: Context, guid: int) -> int:
        """Copper to attach to a character's letter besides the sell price of removed items."""
        return 0

    def move_item(self, row: dict, ctx: Context) -> None:
        """Change ``bag`` and ``slot`` of a character_inventory row whose place changed."""

    # ------------------------------------------------------------------ preparation

    def prepare(self, ctx: Context) -> List[Problem]:
        problems: List[Problem] = []
        st = ctx.state
        conn = ctx.source

        problems += self._check_columns(ctx)
        if [p for p in problems if p.level == "error"]:
            return problems
        online = query(conn, f"SELECT COUNT(*) FROM {ctx.src('characters')} WHERE online <> 0")[0][0]
        if online:
            problems.append(Problem(
                "warning" if ctx.options.ignore_online else "error",
                f"{online} characters are flagged online. Stop the {self.source.name} server before migrating "
                "(after a crash the flag can be stale; then use --ignore-online)."))

        chars = query(conn, f"SELECT guid, class, level FROM {ctx.src('characters')}")
        st["class"] = {guid: cls for guid, cls, _ in chars}
        st["level"] = {guid: level for guid, _, level in chars}
        if ctx.options.keep_talents and not self.offers_keep_talents:
            problems.append(Problem(
                "warning", f"--keep-talents is not available for this step: the talent trees of {self.expansion} "
                           "were redesigned, so every talent is reset, as on retail"))
        st["mailed_items"] = {}         # item guid -> why it is mailed to its owner
        problems += self.check_source(ctx)

        st["homebind"] = {row[0]: row[1:] for row in query(
            conn, f"SELECT guid, map, zone, position_x, position_y, position_z FROM {ctx.src('character_homebind')}")}

        problems += self._scan_items(ctx)
        problems += self._check_quests(ctx)

        st["spells"] = player_data.spell_changes(self.source.version, self.target.version)
        # a world database can add spells its client lacks (spell_template)
        st["custom_spells"] = {spell for (spell,) in _world_rows(ctx, ctx.world_db, "spell_template", ("id",))}
        problems += self._plan_talents(ctx) if self.talents_in_spells else self._plan_talent_table(ctx)
        st["target_talents"] = (set(player_data.TalentTrees(self.target.version).rank_of)
                                if player_data.TalentTrees.exists(self.target.version) else set())
        st["pet_talent_spells"] = self._pet_talent_spells() if self.resets_pet_talents else frozenset()
        targets = sorted(set(st["spells"].merged_ranks.values()))
        st["merged_have"] = {table: self._spell_owners(ctx, table, targets) for table in ("character_spell", "pet_spell")}
        if self.carries_guild_bank:
            problems += self._plan_guild_bank(ctx)
            problems += self._check_skills(ctx)
        problems += self.prepare_step(ctx)
        return problems

    def _pet_talent_spells(self) -> FrozenSet[int]:
        spells = set(player_data.TalentTrees(self.source.version).pet_talents)
        if player_data.TalentTrees.exists(self.target.version):
            spells |= player_data.TalentTrees(self.target.version).pet_talents
        return frozenset(spells)

    def _spell_owners(self, ctx: Context, table: str, spells: List[int]) -> Set[Tuple[int, int]]:
        """(guid, spell) rows of ``table`` among ``spells``."""
        found = set()
        for chunk in _chunks(spells):
            found.update(query(ctx.source, f"SELECT guid, spell FROM {ctx.src(table)} "
                                           f"WHERE spell IN ({', '.join(['%s'] * len(chunk))})", chunk))
        return found

    def _check_columns(self, ctx: Context) -> List[Problem]:
        missing = [f"`{table}`.`{column}`" for table, columns in self.required_columns.items()
                   if table in ctx.source_schema
                   for column in columns if column not in {c.name for c in ctx.source_schema[table]}]
        if not missing:
            return []
        return [Problem(
            "error", f"`{ctx.source_db}` is older than the newest {self.source.name} character database: it has "
                     f"no {', '.join(missing)}, so data stored the old way would be lost. Update it with the "
                     f"official {self.source.name} database updates first (or start the {self.source.name} "
                     "server once with automatic database updates), then migrate.")]

    def _scan_items(self, ctx: Context) -> List[Problem]:
        problems = []
        st = ctx.state
        source, target = self.source, self.target
        st["world_items"] = world_items = {
            entry for (entry,) in query(ctx.source, f"SELECT entry FROM {q(ctx.world_db)}.item_template")}
        removed: Dict[int, str] = {}
        unknown: Dict[int, tuple] = {}     # guid -> (entry, is_bag, owner, count) for templates the new core lacks
        stacked: Dict[int, Tuple[int, int]] = {}     # guid -> (entry, count) for stack counts above 1
        broken = []
        st["outdated_items"] = outdated = {}     # guid -> core whose layout the item still has
        cur = ctx.source.cursor(buffered=False)
        cur.execute(f"SELECT guid, owner_guid, data FROM {ctx.src('item_instance')}")
        for guid, owner, data in cur:
            try:
                values = packed.parse(data)
            except ValueError:
                values = []
            if len(values) not in (source.item_values, source.bag_values):
                upgraded, version = self._upgrade_item(values)
                if upgraded is None:
                    broken.append(guid)
                    removed[guid] = (f"corrupt item data ({len(values)} values; {source.name} needs "
                                     f"{source.item_values} or {source.bag_values})")
                    continue
                outdated[guid] = version
                values = upgraded
            self.inspect_item(ctx, guid, values)
            entry = values[source.item_entry]
            if values[source.item_stack] > 1:
                stacked[guid] = (entry, values[source.item_stack])
            if entry not in world_items:
                unknown[guid] = (entry, len(values) == source.bag_values,
                                 owner or values[source.item_owner], max(1, values[source.item_stack]))
        cur.close()

        if outdated:
            versions = Counter(outdated.values())
            listed = ", ".join(f"{n} of {CORES[v].name}" for v, n in sorted(versions.items()))
            problems.append(Problem(
                "info", f"{len(outdated)} items still have the layout of an older core ({listed}), e.g. guid "
                        f"{sorted(outdated)[:5]}: an earlier migration copied them without converting them, and "
                        f"{source.name} would delete them at login. They are converted along with the rest."))
        if broken:
            problems.append(Problem(
                "warning" if ctx.options.allow_broken_items else "error",
                f"{len(broken)} items have corrupt data (e.g. guid {broken[:5]}); {source.name} cannot load them "
                "either. Use --allow-broken-items to leave them out."))

        remap = self._renumbered_items(ctx, {entry for entry, *_ in unknown.values()})
        st["item_remap"] = remap
        renumbered = Counter(entry for entry, *_ in unknown.values() if entry in remap)
        if renumbered:
            listed = ", ".join(f"{old} -> {remap[old]} ({n}x)" for old, n in renumbered.most_common(10))
            problems.append(Problem(
                "info", f"{sum(renumbered.values())} items were renumbered in {target.name} (same name, slot and "
                        f"model) and keep existing under the new id: {listed}"))

        gone = Counter(entry for entry, *_ in unknown.values() if entry not in remap)
        st["item_info"] = self._item_info(ctx, gone)
        kept = self._keepable_templates(ctx, gone, problems)
        st["templates_to_copy"] = sorted(kept)

        lost: Dict[int, Counter] = defaultdict(Counter)       # owner -> entry -> number of items
        removed_bags = set()
        unheard = Counter()       # entry -> items whose template neither world database has
        for guid, (entry, is_bag, owner, count) in unknown.items():
            if entry in remap or entry in kept:
                continue
            if ctx.source_world_db and entry not in st["item_info"]:
                # the old core deletes an item without a template when it loads it, so the owner
                # never had it in game: no letter about it
                removed[guid] = f"item {entry} exists in neither {ctx.source_world_db} nor {ctx.world_db}"
                unheard[entry] += 1
            else:
                removed[guid] = f"item {entry} does not exist in {ctx.world_db}"
                lost[owner][entry] += count
            if is_bag:
                removed_bags.add(guid)
        st["lost_items"] = lost
        #: guid -> (entry, count, owner) of the removed items whose template the new world database lacks
        st["removed_item_entry"] = {guid: (unknown[guid][0], unknown[guid][3], unknown[guid][2])
                                    for guid in removed if guid in unknown}
        if unheard:
            listed = ", ".join(f"item {entry} ({n}x)" for entry, n in unheard.most_common(10))
            problems.append(Problem(
                "info", f"{sum(unheard.values())} items use item templates that exist in neither "
                        f"{ctx.source_world_db} nor {ctx.world_db}: {listed}. {source.name} deletes such items "
                        "when it loads them, so they are removed without a letter to their owners."))
        missing = Counter({entry: n for entry, n in gone.items() if entry not in kept and entry not in unheard})
        if missing:
            listed = ", ".join(f"{self._item_name(ctx, entry)} [{entry}] ({n}x)" for entry, n in missing.most_common(10))
            price = ("with their sell price" if ctx.source_world_db else
                     "(without the sell price: the source world database was not found)")
            problems.append(Problem(
                "warning", f"{sum(missing.values())} items use {len(missing)} item templates that do not exist "
                           f"in {ctx.world_db}: {listed}. They are removed, and their owners get a letter "
                           f"{price}."))

        st["removed_items"] = removed
        problems += self._plan_stacks(ctx, stacked, kept)
        problems += self._find_orphans(ctx)
        st["moved_items"] = set()
        problems += self.plan_items(ctx)
        st["removed_bags"] = removed_bags
        st["bag_contents_left"] = 0
        if removed_bags:
            orphans = st["orphans"]
            left = 0
            for chunk in _chunks(sorted(removed_bags)):
                rows = query(ctx.source, f"SELECT item FROM {ctx.src('character_inventory')} WHERE bag IN "
                                         f"({', '.join(['%s'] * len(chunk))})", chunk)
                left += sum(1 for (item,) in rows if item not in removed and item not in st["moved_items"]
                            and item not in orphans["character_inventory"])
            st["bag_contents_left"] = left
            if left:
                problems.append(Problem("warning", f"{left} items are inside removed bags; {target.name} mails "
                                                   f"them to their owners at login"))
        self._plan_mail(ctx)
        return problems

    def _upgrade_item(self, values: List[int]) -> Tuple[Optional[List[int]], Optional[int]]:
        """An item in the exact layout of an older core, converted to the source core's layout, and
        that core; (None, None) for data that fits no core."""
        for version in range(self.source.version - 1, -1, -1):
            core = CORES[version]
            if len(values) in (core.item_values, core.bag_values):
                for step in range(version, self.source.version):
                    values, _ = item_data.CONVERTERS[step](values)
                return values, version
        return None, None

    def _plan_mail(self, ctx: Context) -> None:
        """Mails whose items are all gone, and auctions that are cancelled (``removed_items`` and
        ``orphans`` must be final)."""
        st = ctx.state
        removed, orphans = st["removed_items"], st["orphans"]
        # mails whose every item is removed must not claim to have items
        per_mail = defaultdict(lambda: [0, 0])
        for mail_id, item_guid in query(ctx.source, f"SELECT mail_id, item_guid FROM {ctx.src('mail_items')}"):
            per_mail[mail_id][0] += 1
            per_mail[mail_id][1] += item_guid in removed or (mail_id, item_guid) in orphans["mail_items"]
        st["mails_without_items"] = {m for m, (total, gone_items) in per_mail.items()
                                     if gone_items and gone_items == total}

        # their bids are mailed back
        st["cancelled_auctions"] = [
            row for row in query(ctx.source, f"SELECT id, houseid, itemguid, item_template, buyguid, lastbid, "
                                             f"item_randompropertyid, item_count FROM {ctx.src('auction')}")
            if row[2] in removed or row[0] in orphans["auction"]]

    def _find_orphans(self, ctx: Context) -> List[Problem]:
        """Rows that already point at an item or a mail that does not exist in the source.

        The new core never sees most of them: it loads inventory and mail items joined to their
        item.  It deletes an auction without an item at startup, and the bid on it is lost.
        Mail items whose mail is gone are worse: the next mail given their mail id, by this
        migration or later by the server, could show them.  All of them are left out, and the
        bids on such auctions are mailed back.
        """
        tables = set(ctx.source_schema)
        items = ctx.src("item_instance")
        orphans: Dict[str, dict] = {"character_inventory": {}, "mail_items": {}, "auction": {}, "character_gifts": {},
                                    "guild_bank_item": {}}
        ctx.state["orphans"] = orphans
        for (item,) in query(ctx.source, f"SELECT c.item FROM {ctx.src('character_inventory')} c "
                                         f"LEFT JOIN {items} i ON i.guid = c.item WHERE i.guid IS NULL"):
            orphans["character_inventory"][item] = f"the item does not exist ({ALREADY_MISSING})"
        for mail_id, item_guid, no_mail, no_item in query(
                ctx.source, f"SELECT m.mail_id, m.item_guid, p.id IS NULL, i.guid IS NULL "
                            f"FROM {ctx.src('mail_items')} m LEFT JOIN {ctx.src('mail')} p ON p.id = m.mail_id "
                            f"LEFT JOIN {items} i ON i.guid = m.item_guid WHERE p.id IS NULL OR i.guid IS NULL"):
            what = ("neither the mail nor the item exists" if no_mail and no_item else
                    "the mail does not exist" if no_mail else "the item does not exist")
            orphans["mail_items"][(mail_id, item_guid)] = f"{what} ({ALREADY_MISSING})"
        for (auction_id,) in query(ctx.source, f"SELECT a.id FROM {ctx.src('auction')} a "
                                               f"LEFT JOIN {items} i ON i.guid = a.itemguid WHERE i.guid IS NULL"):
            orphans["auction"][auction_id] = (f"auction of an item that does not exist ({ALREADY_MISSING}; "
                                              f"{self.target.name} would delete it at startup)")
        if "character_gifts" in tables:
            for (item,) in query(ctx.source, f"SELECT g.item_guid FROM {ctx.src('character_gifts')} g "
                                             f"LEFT JOIN {items} i ON i.guid = g.item_guid WHERE i.guid IS NULL"):
                orphans["character_gifts"][item] = f"the wrapped item does not exist ({ALREADY_MISSING})"
        if "guild_bank_item" in tables:
            for (item,) in query(ctx.source, f"SELECT g.item_guid FROM {ctx.src('guild_bank_item')} g "
                                             f"LEFT JOIN {items} i ON i.guid = g.item_guid WHERE i.guid IS NULL"):
                orphans["guild_bank_item"][item] = f"the item does not exist ({ALREADY_MISSING})"

        counts = {table: len(rows) for table, rows in orphans.items() if rows}
        if not counts:
            return []
        listed = ", ".join(f"{n} in {table}" for table, n in sorted(counts.items(), key=lambda c: -c[1]))
        return [Problem(
            "info", f"{sum(counts.values())} rows point at items or mail that do not exist, already in the source "
                    f"database ({listed}). They are left out: {self.target.name} would ignore them or delete them "
                    "at startup, and mail items whose mail is gone could turn up in a later mail that gets the same "
                    "id. Bids on such auctions are mailed back.")]

    def _plan_stacks(self, ctx: Context, stacked: Dict[int, Tuple[int, int]], kept: Set[int]) -> List[Problem]:
        """Stack counts the new core does not accept.

        A bag or quiver with a stack count above 1 is corrupt: bags never stack, in any version
        (such bags come from playerbots).  The new core refuses it at login when the item
        is unique, e.g. a quest reward bag, because CanTakeMoreSimilarItems compares the stack
        count with MaxCount; the bag is mailed together with everything in it.  Other items are
        split into that many separate items.  Their count is set to 1.

        Any other stack bigger than the new core allows is left alone: the core splits it over
        free bag slots when it loads the character or the item is taken from the mail.  Such
        stacks were valid once (Shredder Operating Manual pages stack to 10 in vanilla, then to
        1), possibly several expansions ago, so the world databases of this step cannot tell.
        """
        st = ctx.state
        st["unstackable"] = set()
        stacked = {guid: v for guid, v in stacked.items() if guid not in st["removed_items"]}
        if not stacked:
            return []
        source, target = self.source, self.target
        old = _stack_sizes(ctx, ctx.source_world_db, {entry for entry, _ in stacked.values()}, source)
        new = _stack_sizes(ctx, ctx.world_db, {self._entry(ctx, entry) for entry, _ in stacked.values()}, target)
        corrupt, too_big, biggest = Counter(), Counter(), {}
        for guid, (entry, count) in stacked.items():
            # a kept template is copied from the source world database, stack size included
            info = old.get(entry) if entry in kept else new.get(self._entry(ctx, entry))
            if info is None or count <= info[1]:
                continue
            name, size, item_class = old.get(entry, info)[0], info[1], old.get(entry, info)[2]
            if size == 1 and item_class in CONTAINER_CLASSES:
                st["unstackable"].add(guid)
                corrupt[(entry, name)] += 1
            else:
                too_big[(entry, name)] += 1
                biggest[(entry, name)] = (max(count, biggest.get((entry, name), (0, 0))[0]), size)

        def listed(counter: Counter) -> str:
            return ", ".join(f"{name} [{entry}] ({n}x)" for (entry, name), n in counter.most_common(5))

        problems = []
        if corrupt:
            problems.append(Problem(
                "info", f"{sum(corrupt.values())} items that cannot stack have a stack count above 1, e.g. "
                        f"{listed(corrupt)}. Their count is set to 1: {target.name} would refuse unique ones at "
                        "login and could split others into copies."))
        if too_big:
            sizes = "; ".join(f"{key[1]} up to {biggest[key][0]}, {target.name} allows {biggest[key][1]}"
                              for key, _ in too_big.most_common(3))
            problems.append(Problem(
                "info", f"{sum(too_big.values())} items are stacked higher than {target.name} allows ({sizes}). "
                        f"They are left as they are: {target.name} splits them over free bag slots when the "
                        "character logs in or takes them from the mail, and mails them when the bags are full."))
        return problems

    def _renumbered_items(self, ctx: Context, entries) -> Dict[int, int]:
        """Old item ids that the new core has under another id: same name, slot and model, one match only.

        Blizzard re-created some items in 2.0 (e.g. Dented Buckler 1166 became 17183).
        """
        if not entries or not ctx.source_world_db:
            return {}
        matches = defaultdict(set)
        for chunk in _chunks(sorted(entries)):
            for old, new in query(
                    ctx.source,
                    f"SELECT o.entry, n.entry FROM {q(ctx.source_world_db)}.item_template o "
                    f"JOIN {q(ctx.world_db)}.item_template n ON n.name = o.name "
                    "AND n.InventoryType = o.InventoryType AND n.displayid = o.displayid "
                    f"WHERE o.entry IN ({', '.join(['%s'] * len(chunk))})", chunk):
                matches[old].add(new)
        return {old: next(iter(new)) for old, new in matches.items() if len(new) == 1}

    def _item_info(self, ctx: Context, entries: Iterable[int]) -> Dict[int, Tuple[str, int]]:
        """Name and sell price (copper) of old item templates, from the source world database."""
        entries = sorted(entries)
        if not entries or not ctx.source_world_db:
            return {}
        info = {}
        for chunk in _chunks(entries):
            for entry, name, price in query(
                    ctx.source, f"SELECT entry, name, SellPrice FROM {q(ctx.source_world_db)}.item_template "
                                f"WHERE entry IN ({', '.join(['%s'] * len(chunk))})", chunk):
                info[entry] = (name, int(price or 0))
        return info

    def _item_name(self, ctx: Context, entry: int) -> str:
        info = ctx.state["item_info"].get(entry)
        return info[0] if info else f"item {entry}"

    def _keepable_templates(self, ctx: Context, gone: Counter, problems: List[Problem]) -> Set[int]:
        """Item templates --keep-removed-items copies into the new world database."""
        if not ctx.options.keep_removed_items or not gone:
            return set()
        if not ctx.source_world_db:
            problems.append(Problem("error", f"--keep-removed-items copies item templates from the "
                                             f"{self.source.name} world database, which was not found (give it "
                                             "with --source-world)"))
            return set()
        client = player_data.client_items(self.target.version)
        known = set(ctx.state["item_info"])
        kept = {entry for entry in gone if entry in known and entry in client}
        if kept:
            listed = ", ".join(f"{self._item_name(ctx, e)} [{e}]" for e in sorted(kept)[:10])
            problems.append(Problem(
                "info", f"--keep-removed-items: {sum(gone[e] for e in kept)} items keep existing; {len(kept)} item "
                        f"templates are copied from {ctx.source_world_db} into {ctx.world_db}: {listed}"))
        unseen = sorted(e for e in gone if e in known and e not in client)
        if unseen:
            problems.append(Problem(
                "warning", f"--keep-removed-items: the {self.target.client} client does not know item templates "
                           f"{unseen[:10]}, so those items are removed anyway"))
        return kept

    def _entry(self, ctx: Context, entry: int) -> int:
        return ctx.state["item_remap"].get(entry, entry)

    def _check_quests(self, ctx: Context) -> List[Problem]:
        world = {e for (e,) in query(ctx.source, f"SELECT entry FROM {q(ctx.world_db)}.quest_template")}
        used = {e for (e,) in query(ctx.source, f"SELECT DISTINCT quest FROM {ctx.src('character_queststatus')}")}
        ctx.state["missing_quests"] = used - world
        if ctx.state["missing_quests"]:
            return [Problem("warning", f"{len(ctx.state['missing_quests'])} quests in quest logs do not exist in "
                                       f"{ctx.world_db}; their progress is dropped")]
        return []

    def _plan_talents(self, ctx: Context) -> List[Problem]:
        """Talent points each character spent, and with --keep-talents which talents survive.

        This is for cores that keep talents in character_spell, as the target's own talent
        reset does; a step whose target keeps them elsewhere overrides it.
        """
        st = ctx.state
        source, target = self.source.version, self.target.version
        old = player_data.TalentTrees(source)
        new = player_data.TalentTrees(target)
        st["talents_to_remove"] = player_data.talents_dropped_between(source, target)
        keep = ctx.options.keep_talents
        teaches = self._talent_teaches(ctx, new)
        follows, st["baseline_talents"] = self._talent_followers(ctx, old, new, teaches)

        wanted = (set(old.rank_of) | set(new.rank_of) | {s for spells in teaches.values() for s in spells}
                  | {f for by_spell in follows.values() for f in by_spell})
        known = self._known_spells(ctx, wanted)
        st["follower_strip"] = {}       # guid -> {spell: why}

        st["talent_points"] = {}        # guid -> talent points spent in the old trees
        st["kept_talents"] = {}         # guid -> player_data.KeptTalents
        for guid, spells in known.items():
            cls = st["class"].get(guid)
            if cls is None:
                continue
            points = sum(old.learned(spells, cls).values())
            if points:
                st["talent_points"][guid] = points
            kept = new.carry_over(spells, cls, st["level"][guid], teaches) if keep else None
            if kept:
                st["kept_talents"][guid] = kept
            kept_spells = set()
            for spell in kept.keep if kept else ():
                tid, rank = new.rank_of[spell]
                kept_spells.update(new.talents[tid].ranks[:rank])
            # the new core's own talent reset disables what follows a talent it knows, and gives it
            # back when the talent is learned again; the rest is left out here
            handled = {s for s in spells if s in new.rank_of} - set(kept.drop if kept else ())
            strip = self._strip_followers(spells, follows.get(cls, {}),
                                          kept_spells | handled | st["baseline_talents"], {})
            if strip:
                st["follower_strip"][guid] = strip
        return self._kept_talents_summary(ctx)

    def _plan_talent_table(self, ctx: Context) -> List[Problem]:
        """Talents for a core that keeps them in character_talent, not character_spell (M2 on).

        Such a core deletes every character_spell row that is one of its talent ranks (logging an
        error, Player::_LoadSpells), and its talent reset only touches character_talent.  So the
        migration takes every talent out of character_spell, together with what a character has
        only because of a talent: the spells it taught and the trainer ranks that need it
        (Mortal Strike rank 2 and up).  Otherwise those would stay as free spells.  With
        --keep-talents (where offered), the old talents that still form legal trees go to
        character_talent and keep what comes with them.  A target without talent data (MaNGOS
        Four) only loses the old talents and what came with them.
        """
        st = ctx.state
        old = player_data.TalentTrees(self.source.version)
        new = (player_data.TalentTrees(self.target.version)
               if player_data.TalentTrees.exists(self.target.version) else None)
        old_by_class = old.spells_by_class()
        new_ranks = set(new.rank_of) if new else set()
        teaches = self._talent_teaches(ctx, new) if new else {}
        follows, baseline = self._talent_followers(ctx, old, new, teaches)
        st["baseline_talents"] = baseline
        wanted = set(old.rank_of) | new_ranks | {f for by_spell in follows.values() for f in by_spell}
        known = self._known_spells(ctx, wanted)
        keep = ctx.options.keep_talents and self.offers_keep_talents and new is not None
        kept_as_talent = f"talent kept: {self.target.name} stores talents in character_talent, not character_spell"

        st["talent_points"] = {}        # guid -> talent points spent in the old trees
        st["kept_talents"] = {}         # guid -> KeptRanks
        st["talent_strip"] = {}         # guid -> {spell: why it leaves character_spell}
        for guid, spells in known.items():
            cls = st["class"].get(guid)
            if cls is None:
                continue
            own = spells & old_by_class.get(cls, frozenset())
            points = sum(old.learned(own, cls).values())
            if points:
                st["talent_points"][guid] = points
            kept_spells: Set[int] = set()
            if keep:
                kept = new.legal(new.learned(own, cls))
                kept_points = sum(kept.values())
                if kept and kept_points <= player_data.talent_points_for_level(st["level"][guid]):
                    kept_spells = {s for tid, rank in kept.items() for s in new.talents[tid].ranks[:rank]}
                    add = {t for s in kept_spells for t in teaches.get(s, ())} - spells
                    st["kept_talents"][guid] = KeptRanks(kept_points, kept, frozenset(add))

            strip: Dict[int, str] = {}
            for spell in spells & (own | new_ranks):
                if spell in kept_spells:
                    strip[spell] = kept_as_talent
                elif spell in baseline:
                    continue                # a normal spell in the new expansion (Blessing of Kings in WotLK, ...)
                elif spell in own and spell not in new_ranks:
                    strip[spell] = self.old_talent
                elif spell in own:
                    strip[spell] = (f"talent that does not fit the talent trees of {self.expansion} (its points are "
                                    "refunded)" if guid in st["kept_talents"] else "talents are reset")
                else:
                    strip[spell] = (f"talent spell that {self.target.name} would delete at login (it keeps talents "
                                    "in character_talent)")
            # what comes with a talent of the character's class, and with a talent spell of another
            # class (the new core deletes that too)
            safe = kept_spells | baseline
            self._strip_followers(spells, follows.get(cls, {}), safe, strip)
            for spell in [s for s, why in strip.items() if why.startswith("talent spell that")]:
                for follower in old.followers(spell) | (new.followers(spell) if new else set()):
                    if follower in spells and follower not in strip:
                        strip[follower] = CAME_WITH_TALENT
            if strip:
                st["talent_strip"][guid] = strip
        if "character_talent" in ctx.source_schema:
            # a source that keeps talents in character_talent (M2 on): points spent in the busier spec
            for guid, points in query(ctx.source, f"SELECT guid, MAX(points) FROM (SELECT guid, spec, "
                                                  f"SUM(current_rank + 1) AS points FROM {ctx.src('character_talent')} "
                                                  "GROUP BY guid, spec) AS specs GROUP BY guid"):
                if guid in st["class"] and points:
                    st["talent_points"][guid] = max(int(points), st["talent_points"].get(guid, 0))
        return self._kept_talents_summary(ctx)

    def _talent_followers(self, ctx: Context, old: player_data.TalentTrees, new: Optional[player_data.TalentTrees],
                          teaches: Dict[int, Set[int]]) -> Tuple[Dict[int, Dict[int, Set[int]]], Set[int]]:
        """What comes with the talents of each class, and the old talents that became normal spells.

        Returns class -> {spell: the talent rank spells it comes with}, for the spells a talent
        teaches and the trainer ranks that need the talent (Mortal Strike rank 2 and up), in the
        old and the new trees.  A character can have those without the talent spell itself
        (playerbots learn every rank a trainer has), and the new core's talent reset only removes
        what follows a talent the character knows.  The second value: old talent spells that are
        no talent in the new core but that its trainers teach, such as Blessing of Kings in WotLK (not
        an id the new client reuses for another spell, such as Tactical Mastery rank 4, which is
        Stance Mastery in TBC).
        """
        trainers = {spell for table in ("npc_trainer", "npc_trainer_template")
                    for (spell,) in _world_rows(ctx, ctx.world_db, table, ("spell",))}
        renamed = player_data.spell_changes(self.source.version, self.target.version).renamed
        new_ranks = set(new.rank_of) if new else set()
        baseline = {spell for spell in old.rank_of
                    if spell not in new_ranks and spell in trainers and spell not in renamed}
        by_class: Dict[int, Dict[int, Set[int]]] = defaultdict(lambda: defaultdict(set))
        for trees in (old, new) if new else (old,):
            for spell, (tid, _) in trees.rank_of.items():
                followers = (old.followers(spell) | (new.followers(spell) if new else set())
                             | set(teaches.get(spell, ())))
                for follower in followers - set(old.rank_of) - new_ranks:
                    by_class[trees.class_of(tid)][follower].add(spell)
        return by_class, baseline

    @staticmethod
    def _strip_followers(spells: Set[int], follows: Dict[int, Set[int]], safe: Set[int],
                         strip: Dict[int, str]) -> Dict[int, str]:
        """Add to ``strip`` the spells among ``spells`` that come only with talents not in ``safe``."""
        for spell in spells:
            if spell in follows and spell not in strip and not follows[spell] & safe:
                strip[spell] = CAME_WITH_TALENT
        return strip

    def _known_spells(self, ctx: Context, wanted: Iterable[int]) -> Dict[int, Set[int]]:
        """guid -> the spells among ``wanted`` that the character knows."""
        known: Dict[int, Set[int]] = defaultdict(set)
        for chunk in _chunks(sorted(wanted)):
            for guid, spell in query(ctx.source, f"SELECT guid, spell FROM {ctx.src('character_spell')} "
                                                 f"WHERE spell IN ({', '.join(['%s'] * len(chunk))})", chunk):
                known[guid].add(spell)
        return known

    def _kept_talents_summary(self, ctx: Context) -> List[Problem]:
        if not ctx.options.keep_talents:
            return []
        st = ctx.state
        kept = st["kept_talents"]
        refunded = sum(max(0, st["talent_points"].get(guid, 0) - k.points) for guid, k in kept.items())
        reset = sum(1 for guid in st["talent_points"] if guid not in kept)
        return [Problem("info", f"--keep-talents: {len(kept)} characters keep {sum(k.points for k in kept.values())} "
                                f"talent points that fit the talent trees of {self.expansion} and get {refunded} back "
                                f"to spend; {reset} characters have nothing that fits and get a full talent reset")]

    def _talent_teaches(self, ctx: Context, trees: player_data.TalentTrees) -> Dict[int, Set[int]]:
        """Talent rank spell -> spells it teaches in the new core (client data and spell_learn_spell)."""
        teaches: Dict[int, Set[int]] = defaultdict(set)
        for spell, taught in trees.teaches.items():
            teaches[spell].update(taught)
        for entry, spell in _world_rows(ctx, ctx.world_db, "spell_learn_spell", ("entry", "SpellID")):
            if entry in trees.rank_of:
                teaches[entry].add(spell)
        return teaches

    def talent_drop_reason(self, ctx: Context, guid: int, spell: int) -> Optional[str]:
        """Why a character_spell row of a talent is left out, or None to keep it."""
        st = ctx.state
        if not self.talents_in_spells:
            return st["talent_strip"].get(guid, {}).get(spell)
        if spell in st["talents_to_remove"].get(st["class"].get(guid), ()) and spell not in st["baseline_talents"]:
            return self.old_talent
        kept = st["kept_talents"].get(guid)
        if kept and spell in kept.drop:
            return f"talent that does not fit the talent trees of {self.expansion} (its points are refunded)"
        return st["follower_strip"].get(guid, {}).get(spell)

    def _plan_guild_bank(self, ctx: Context) -> List[Problem]:
        """Removed items in a guild bank: their sell price goes to the guild bank's gold."""
        st = ctx.state
        st["guild_refund"] = Counter()
        if "guild_bank_item" not in ctx.source_schema:
            return []
        gone = st["removed_item_entry"]
        lost = st["lost_items"]
        items = Counter()
        for guildid, item in query(ctx.source, f"SELECT guildid, item_guid FROM {ctx.src('guild_bank_item')}"):
            if item not in gone:
                continue
            entry, count, owner = gone[item]
            # the guild gets the money, not a player who once owned the item
            if lost.get(owner, {}).get(entry):
                lost[owner][entry] -= min(count, lost[owner][entry])
                if not lost[owner][entry]:
                    del lost[owner][entry]
                if not lost[owner]:
                    del lost[owner]
            st["guild_refund"][guildid] += st["item_info"].get(entry, ("", 0))[1] * count
            items[guildid] += 1
        if not items:
            return []
        money = sum(st["guild_refund"].values())
        return [Problem("info", f"{sum(items.values())} removed items were in the bank of {len(items)} guilds; "
                                f"their sell price ({money // 10000}g {money // 100 % 100}s {money % 100}c) is "
                                "added to each guild bank's gold")]

    def _check_skills(self, ctx: Context) -> List[Problem]:
        known = player_data.client_skills(self.target.version)
        gone = Counter(skill for (skill,) in query(ctx.source, f"SELECT skill FROM {ctx.src('character_skills')}")
                       if skill not in known)
        ctx.state["skills_gone"] = set(gone)
        if not gone:
            return []
        listed = ", ".join(f"skill {skill} ({n}x)" for skill, n in gone.most_common(10))
        return [Problem("info", f"{sum(gone.values())} character skills do not exist in {self.target.client} "
                                f"({listed}); they are left out. {self.target.name} would skip them and log an "
                                "error every time the character loads.")]

    def _spell_gone(self, ctx: Context, spell: int) -> bool:
        return spell in ctx.state["spells"].removed and spell not in ctx.state["custom_spells"]

    def _spell_gone_reason(self, ctx: Context, spell: int) -> str:
        merged = ctx.state["spells"].merged_ranks.get(spell)
        if merged:
            return f"spell rank merged into {merged} in {self.target.name}"
        return f"spell does not exist in {self.target.name}"

    # ------------------------------------------------------------------ transforms

    def characters(self, row: dict, ctx: Context):
        st = ctx.state
        guid = row["guid"]
        self.convert_character(row, ctx)
        if "equipmentCache" in row:
            row["equipmentCache"] = self._equipment_cache(ctx, row["equipmentCache"])
        if guid in st["kept_talents"]:
            ctx.note("talents kept as far as they fit the new talent trees")
        else:
            row["at_login"] = int(row["at_login"] or 0) | AT_LOGIN_RESET_TALENTS
        row["online"] = 0

        why = None
        if row["map"] not in self.source.open_world_maps:
            why = "inside an instance or battleground"
        elif row["transguid"]:
            why = "on a ship or zeppelin"
        elif (row["taxi_path"] or "").strip():
            why = "on a flight path"
        if why:
            home = st["homebind"].get(guid)
            if home is None:
                ctx.note(f"left in place although {why}: no hearthstone location")
            else:
                row["map"], row["zone"], row["position_x"], row["position_y"], row["position_z"] = home
                row["orientation"] = 0
                row["trans_x"] = row["trans_y"] = row["trans_z"] = row["trans_o"] = 0
                row["transguid"] = 0
                row["taxi_path"] = ""
                ctx.note(f"moved to hearthstone location (was {why})")
        return row

    def _equipment_cache(self, ctx: Context, text: Optional[str]) -> Optional[str]:
        """characters.equipmentCache (item id and enchantments per equipment slot, shown on the
        character screen; the same layout in M0-M2): renumbered items get their new id, items the
        new world database does not have are cleared.  The core rewrites it when it saves."""
        try:
            values = packed.parse(text)
        except ValueError:
            return text
        st = ctx.state
        changed = False
        for index in range(0, len(values) - 1, 2):
            entry = values[index]
            if not entry or entry in st["world_items"] or entry in st["templates_to_copy"]:
                continue
            values[index] = st["item_remap"].get(entry, 0)
            if not values[index]:
                values[index + 1] = 0
            changed = True
        if not changed:
            return text
        ctx.note("character screen equipment updated for renumbered or removed items")
        return packed.dump(values)

    def item_instance(self, row: dict, ctx: Context):
        reason = ctx.state["removed_items"].get(row["guid"])
        if reason:
            return ctx.drop(reason, row["guid"])
        values = packed.parse(row["data"])
        if row["guid"] in ctx.state["outdated_items"]:
            values, _ = self._upgrade_item(values)
            ctx.note("item still in an older core's layout: converted along")
        converted, notes = self.convert_item(values)
        for note in notes:
            ctx.note(note)
        target = self.target
        if row["guid"] in ctx.state["unstackable"]:
            converted[target.item_stack] = 1
            ctx.note("stack count of an item that cannot stack set to 1")
        entry = converted[target.item_entry]
        if entry in ctx.state["item_remap"]:
            converted[target.item_entry] = ctx.state["item_remap"][entry]
            ctx.note(f"renumbered item {entry} -> {converted[target.item_entry]}")
        if row["guid"] in ctx.state["mailed_items"]:
            converted[target.item_owner + 2:target.item_owner + 4] = [0, 0]     # ITEM_FIELD_CONTAINED
        self.adjust_item(ctx, row, converted)
        row["data"] = packed.dump(converted)
        return row

    def character_inventory(self, row: dict, ctx: Context):
        removed = ctx.state["removed_items"]
        reason = removed.get(row["item"]) or ctx.state["orphans"]["character_inventory"].get(row["item"])
        if reason:
            return ctx.drop(reason, (row["guid"], row["item"]))
        mailed = ctx.state["mailed_items"].get(row["item"])
        if mailed:
            return ctx.drop(f"mailed to its owner: {mailed}", (row["guid"], row["item"]))
        if row["bag"] and row["bag"] in removed:
            ctx.note(f"inside a removed bag: {self.target.name} mails it to the owner at login")
        self.move_item(row, ctx)
        row["item_template"] = self._entry(ctx, row["item_template"])
        return row

    def mail(self, row: dict, ctx: Context):
        if row["id"] in ctx.state["mails_without_items"]:
            row["has_items"] = 0
            ctx.note("all attached items were removed")
        return row

    def mail_items(self, row: dict, ctx: Context):
        key = (row["mail_id"], row["item_guid"])
        reason = ctx.state["removed_items"].get(row["item_guid"]) or ctx.state["orphans"]["mail_items"].get(key)
        if reason:
            return ctx.drop(reason, key)
        row["item_template"] = self._entry(ctx, row["item_template"])
        return row

    def auction(self, row: dict, ctx: Context):
        reason = ctx.state["removed_items"].get(row["itemguid"])
        reason = f"auction cancelled: {reason}" if reason else ctx.state["orphans"]["auction"].get(row["id"])
        if reason:
            refund = " - the bid is mailed back" if row["buyguid"] and row["lastbid"] else ""
            return ctx.drop(f"{reason}{refund}", row["id"])
        row["item_template"] = self._entry(ctx, row["item_template"])
        return row

    def character_gifts(self, row: dict, ctx: Context):
        reason = (ctx.state["removed_items"].get(row["item_guid"])
                  or ctx.state["orphans"]["character_gifts"].get(row["item_guid"]))
        if reason:
            return ctx.drop(reason, row["item_guid"])
        row["entry"] = self._entry(ctx, row["entry"])
        return row

    def character_queststatus(self, row: dict, ctx: Context):
        if row["quest"] in ctx.state["missing_quests"]:
            return ctx.drop(f"quest does not exist in {ctx.world_db}", (row["guid"], row["quest"]))
        return row

    def character_spell(self, row: dict, ctx: Context):
        guid, spell = row["guid"], row["spell"]
        reason = self.talent_drop_reason(ctx, guid, spell)
        if reason:
            return ctx.drop(reason, (guid, spell))
        return self._carry_spell(row, ctx, "character_spell")

    def pet_spell(self, row: dict, ctx: Context):
        if row["spell"] in ctx.state["pet_talent_spells"]:
            return ctx.drop("pet talents are reset (the pet gets its talent points back)", (row["guid"], row["spell"]))
        return self._carry_spell(row, ctx, "pet_spell")

    def _carry_spell(self, row: dict, ctx: Context, table: str):
        """A known spell the new client does not have is left out; a rank the new client merged
        into a lower one becomes that rank (once), as characters rarely keep their lower ranks."""
        guid, spell = row["guid"], row["spell"]
        if not self._spell_gone(ctx, spell):
            return row
        merged = ctx.state["spells"].merged_ranks.get(spell)
        given = ctx.state.setdefault("merged_given", set())
        key = (table, guid, merged)
        if (not merged or (guid, merged) in ctx.state["merged_have"][table] or key in given
                or merged in ctx.state["target_talents"]):
            return ctx.drop(self._spell_gone_reason(ctx, spell), (guid, spell))
        given.add(key)
        row["spell"] = merged
        ctx.note(f"spell rank merged in {self.expansion}: replaced by the rank that was kept")
        return row

    def character_action(self, row: dict, ctx: Context):
        st = ctx.state
        action = row["action"]
        if row["type"] == ACTION_BUTTON_SPELL and self._spell_gone(ctx, action):
            merged = st["spells"].merged_ranks.get(action)
            if not merged:
                return ctx.drop(f"spell does not exist in {self.target.name}", (row["guid"], row["button"]))
            row["action"] = merged
            ctx.note(f"button now uses the spell rank {self.target.name} kept")
        elif row["type"] == ACTION_BUTTON_ITEM and action not in st["world_items"]:
            if action in st["item_remap"]:
                row["action"] = st["item_remap"][action]
                ctx.note("button now uses the renumbered item")
            elif action not in st["templates_to_copy"]:
                return ctx.drop(f"item does not exist in {ctx.world_db}", (row["guid"], row["button"]))
        return row

    def guild_bank_item(self, row: dict, ctx: Context):
        item = row["item_guid"]
        reason = ctx.state["removed_items"].get(item) or ctx.state["orphans"]["guild_bank_item"].get(item)
        if reason:
            return ctx.drop(reason, (row["guildid"], row["TabId"], row["SlotId"]))
        row["item_entry"] = self._entry(ctx, row["item_entry"])
        return row

    def guild(self, row: dict, ctx: Context):
        refund = ctx.state["guild_refund"].get(row["guildid"])
        if refund:
            row["BankMoney"] = int(row["BankMoney"] or 0) + refund
            ctx.note("sell price of removed guild bank items added to the guild bank")
        return row

    def character_skills(self, row: dict, ctx: Context):
        if row["skill"] in ctx.state["skills_gone"]:
            return ctx.drop(f"skill does not exist in {self.target.client}", (row["guid"], row["skill"]))
        return row

    def corpse(self, row: dict, ctx: Context):
        if row["map"] not in self.source.open_world_maps or row["instance"]:
            return ctx.drop("corpse inside an instance that no longer exists", row["guid"])
        return row

    # ------------------------------------------------------------------ after the copy

    def finalize(self, ctx: Context) -> None:
        self.save_talents(ctx)
        self._send(ctx, self._auction_refunds(ctx) + self._letters(ctx) + self._item_mails(ctx))
        self._copy_item_templates(ctx)

    def save_talents(self, ctx: Context) -> None:
        """Talents --keep-talents kept, and spells they teach in the new core but did not teach in
        the old one.  A core that stores talents in character_talent gets them there (spec 0,
        the only spec until dual spec is bought)."""
        kept = sorted(ctx.state["kept_talents"].items())
        if not kept:
            return
        cur = ctx.target.cursor()
        if not self.talents_in_spells:
            rows = [(guid, tid, rank - 1, 0) for guid, k in kept for tid, rank in sorted(k.ranks.items())]
            cur.executemany(f"INSERT INTO {ctx.dst('character_talent')} (guid, talent_id, current_rank, spec) "
                            "VALUES (%s, %s, %s, %s)", rows)
            result = ctx.report.table("character_talent")
            result.added += len(rows)
            result.notes["talent kept by --keep-talents"] += len(rows)
        spells = [(guid, spell, 1, 0) for guid, k in kept for spell in sorted(k.add)]
        if spells:
            cur.executemany(f"INSERT INTO {ctx.dst('character_spell')} (guid, spell, active, disabled) "
                            "VALUES (%s, %s, %s, %s)", spells)
            result = ctx.report.table("character_spell")
            result.added += len(spells)
            result.notes[f"spell taught by a kept talent in {self.target.name}"] += len(spells)
        cur.close()

    def refund_subject(self, auction_id: int, item_template: int, random_property: int, count: int) -> str:
        """Subject of the mail that returns a bid on a cancelled auction (the client builds the
        text from it; AuctionHouseHandler.cpp of the target core)."""
        if self.refund_subject_has_auction_id:
            return f"{item_template}:{random_property}:{AUCTION_CANCELLED_TO_BIDDER}:{auction_id}:{count}"
        return f"{item_template}:{random_property}:{AUCTION_CANCELLED_TO_BIDDER}"

    def item_mail_text(self, ctx: Context, guid: int) -> Tuple[str, str]:
        """Subject and body of the mail that brings a character the items in ``mailed_items``."""
        return "Your items", "These items had no place in the new expansion, so they are attached to this letter."

    def _item_mails(self, ctx: Context) -> List[Mail]:
        """Items moved out of places the new core no longer has, mailed to their owners."""
        mailed = ctx.state["mailed_items"]
        if not mailed:
            return []
        per_owner: Dict[int, List[Tuple[int, int]]] = defaultdict(list)
        for chunk in _chunks(sorted(mailed)):
            for owner, item, template in query(
                    ctx.source, f"SELECT guid, item, item_template FROM {ctx.src('character_inventory')} "
                                f"WHERE item IN ({', '.join(['%s'] * len(chunk))})", chunk):
                per_owner[owner].append((item, self._entry(ctx, template)))
        mails = []
        for owner in sorted(per_owner):
            items = sorted(per_owner[owner])
            subject, body = self.item_mail_text(ctx, owner)
            for start in range(0, len(items), MAIL_MAX_ITEMS):
                mails.append(Mail(owner, MAIL_NORMAL, MAIL_STATIONERY_GM, 0, subject, body, 0, LETTER_DAYS,
                                  "items mailed to their owner", tuple(items[start:start + MAIL_MAX_ITEMS])))
        return mails

    def _auction_refunds(self, ctx: Context) -> List[Mail]:
        return [Mail(bidder, MAIL_AUCTION, MAIL_STATIONERY_AUCTION, house,
                     self.refund_subject(auction_id, item_template, random_property, count), "", bid, MAIL_DAYS,
                     "bid refund for an auction whose item no longer exists")
                for auction_id, house, _, item_template, bidder, bid, random_property, count
                in ctx.state["cancelled_auctions"] if bidder and bid]

    def letter_parts(self, ctx: Context, guid: int) -> List[str]:
        """Extra paragraphs for a character's letter (after the talent paragraph)."""
        st = ctx.state
        stripped = list(st.get("follower_strip", {}).get(guid, {}).values())
        stripped += st.get("talent_strip", {}).get(guid, {}).values()
        if CAME_WITH_TALENT not in stripped:
            return []
        return ["Spells that came with talents you no longer have, such as higher ranks of a talent ability, "
                "were removed as well. Your trainer teaches them again once you have the talent."]

    def _letters(self, ctx: Context) -> List[Mail]:
        """One letter per character that lost talents or items."""
        st = ctx.state
        letters = []
        expansion = self.expansion
        extra = {guid: parts for guid in st["class"] for parts in [self.letter_parts(ctx, guid)] if parts}
        for guid in sorted(set(st["talent_points"]) | set(st["lost_items"]) | set(extra)):
            if guid not in st["class"]:
                continue                                 # items of deleted characters
            parts = []
            spent = st["talent_points"].get(guid, 0)
            kept = st["kept_talents"].get(guid)
            if kept:
                refunded = spent - kept.points
                if refunded > 0:
                    parts.append(f"Your talents were kept as far as the new talent trees allow. {refunded} talent "
                                 f"point{'s' if refunded != 1 else ''} did not fit and "
                                 f"{'were' if refunded != 1 else 'was'} refunded: open your talent pane to spend "
                                 f"{'them' if refunded != 1 else 'it'}.")
            elif spent:
                parts.append(self.talent_reset_text)
            parts += extra.get(guid, [])
            refund = 0
            lines = []
            for entry, count in sorted(st["lost_items"].get(guid, {}).items(),
                                       key=lambda item: self._item_name(ctx, item[0])):
                refund += st["item_info"].get(entry, ("", 0))[1] * count
                lines.append(f"- {self._item_name(ctx, entry)}" + (f" x{count}" if count > 1 else ""))
            money = refund + self.letter_money(ctx, guid)
            if lines:
                if len(lines) > LETTER_MAX_ITEMS:
                    lines = lines[:LETTER_MAX_ITEMS] + [f"- and {len(lines) - LETTER_MAX_ITEMS} more"]
                head = "These items no longer exist and were removed"
                head += ". Their sell price is attached to this letter:" if refund else ":"
                parts.append("\n".join([head] + lines))
            if parts:
                body = f"Welcome to {expansion}!\n\n" + "\n\n".join(parts)
                letters.append(Mail(guid, MAIL_NORMAL, MAIL_STATIONERY_GM, 0, f"Welcome to {expansion}", body,
                                    money, LETTER_DAYS, f"letter about the move to {expansion}"))
        return letters

    def _send(self, ctx: Context, mails: Sequence[Mail]) -> None:
        if not mails:
            return
        ctx.table = "mail"
        cur = ctx.target.cursor()
        # above every mail id in use, by mail items too: a letter must never pick up the items of
        # a mail that once had its id
        cur.execute(f"SELECT GREATEST((SELECT COALESCE(MAX(id), 0) FROM {ctx.dst('mail')}), "
                    f"(SELECT COALESCE(MAX(mail_id), 0) FROM {ctx.dst('mail_items')}))")
        next_id = int(cur.fetchone()[0]) + 1
        now = int(time.time())
        rows, attached = [], []
        for offset, m in enumerate(mails):
            rows.append((next_id + offset, m.message_type, m.stationery, 0, m.sender, m.receiver, m.subject, m.body,
                         1 if m.items else 0, now + m.days * 86400, now, m.money, 0, 0))
            attached += [(next_id + offset, item, template, m.receiver) for item, template in m.items]
            ctx.note(m.note)
        cur.executemany(
            f"INSERT INTO {ctx.dst('mail')} (id, messageType, stationery, mailTemplateId, sender, receiver, "
            "subject, body, has_items, expire_time, deliver_time, money, cod, checked) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)", rows)
        if attached:
            cur.executemany(f"INSERT INTO {ctx.dst('mail_items')} (mail_id, item_guid, item_template, receiver) "
                            "VALUES (%s, %s, %s, %s)", attached)
            result = ctx.report.table("mail_items")
            result.added += len(attached)
            result.notes["item mailed to its owner"] += len(attached)
        cur.close()
        ctx.report.table("mail").added += len(rows)
        ctx.table = ""

    def _copy_item_templates(self, ctx: Context) -> None:
        """--keep-removed-items: add the missing item templates to the new world database (last, as it
        is the only write outside the new character database)."""
        entries = ctx.state["templates_to_copy"]
        if not entries:
            return
        source_columns = set(_columns(ctx, ctx.source_world_db, "item_template"))
        columns = ", ".join(q(c) for c in _columns(ctx, ctx.world_db, "item_template") if c in source_columns)
        listed = ", ".join(str(e) for e in entries)
        cur = ctx.target.cursor()
        cur.execute(f"INSERT INTO {q(ctx.world_db)}.item_template ({columns}) SELECT {columns} "
                    f"FROM {q(ctx.source_world_db)}.item_template WHERE entry IN ({listed})")
        cur.close()
        ctx.report.details["World database changes"] = (
            f"{len(entries)} item templates copied from `{ctx.source_world_db}` into `{ctx.world_db}` "
            f"(--keep-removed-items). To undo: DELETE FROM `{ctx.world_db}`.`item_template` "
            f"WHERE entry IN ({listed});")

    def expected_orphans(self, ctx: Context) -> Dict[str, int]:
        """Links the migration breaks on purpose (checked by the post-migration validation)."""
        return {"inventory bag -> item_instance": ctx.state.get("bag_contents_left", 0)}


def _chunks(values: List[int], size: int = 1000) -> Iterable[List[int]]:
    for start in range(0, len(values), size):
        yield values[start:start + size]


#: item_template.class of bags (ITEM_CLASS_CONTAINER) and quivers (ITEM_CLASS_QUIVER), ItemPrototype.h
CONTAINER_CLASSES = (1, 11)
#: GetMaxStackSize of a template without a stack limit (src/game/Object/ItemPrototype.h of MaNGOS Two)
UNLIMITED_STACK = 0x7FFFFFFF - 1


def _stack_sizes(ctx: Context, database: str, entries: Iterable[int], core: Core) -> Dict[int, Tuple[str, int, int]]:
    """Name, stack size (at least 1) and item class of item templates in the world database of ``core``."""
    if not database:
        return {}
    sizes = {}
    for chunk in _chunks(sorted(entries)):
        for entry, name, stackable, item_class in query(
                ctx.source, f"SELECT entry, name, stackable, class FROM {q(database)}.item_template "
                            f"WHERE entry IN ({', '.join(['%s'] * len(chunk))})", chunk):
            stackable = int(stackable or 0)
            if stackable < 1 and core.unlimited_stacks_below_one:
                stackable = UNLIMITED_STACK
            sizes[entry] = (name, max(1, stackable), int(item_class))
    return sizes


def _columns(ctx: Context, database: str, table: str) -> List[str]:
    return [name for (name,) in query(
        ctx.source, "SELECT COLUMN_NAME FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = %s "
                    "AND TABLE_NAME = %s ORDER BY ORDINAL_POSITION", (database, table))]


def _world_rows(ctx: Context, database: str, table: str, columns: Sequence[str]) -> list:
    """Rows of a world database table, or none if the table or one of the columns does not exist."""
    if not set(columns) <= set(_columns(ctx, database, table)):
        return []
    return query(ctx.source, f"SELECT {', '.join(q(c) for c in columns)} FROM {q(database)}.{q(table)}")
