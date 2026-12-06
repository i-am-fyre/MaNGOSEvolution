"""MaNGOS One (2.4.3) -> MaNGOS Two (3.3.5a).

Tables not listed in the rules are copied as they are (the columns both versions share; new
columns get their defaults).  What every expansion step does (items, talents, letters, ...) is
in expansion.py; this module adds what is special about TBC -> WotLK.  Everything was checked
against the source of both cores (github.com/mangosone/server and github.com/mangostwo/server).

Achievements need no work: MaNGOS Two checks every achievement criterion each time a character
loads (Player::LoadFromDB -> AchievementMgr::CheckAllAchievementCriteria), so migrated
characters earn what they already qualify for, as on retail when 3.0.2 arrived.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from typing import Dict, List, Tuple

from ..db import q, query
from ..engine import SKIP, Context, Rule
from ..formats import item_data, packed
from ..report import Problem
from .expansion import ExpansionStep, _chunks

# Group::m_groupType (GroupType in Object/Group.h of MaNGOS Two); MaNGOS One stores isRaid
GROUPTYPE_NORMAL = 0
GROUPTYPE_RAID = 2
#: characters.drunk: MaNGOS One keeps 0-65535 (uint16 m_drunk), MaNGOS Two 0-100 (uint8,
#: Player::SetDrunkValue); MaNGOS Two lowers it by one every 9 seconds offline anyway
M1_DRUNK_MAX = 0xFFFF
M2_DRUNK_MAX = 100
#: item_template.BagFamily of currency tokens, and the inventory slots of the currency tab
#: (Object/ItemPrototype.h, Object/Player.h of MaNGOS Two)
BAG_FAMILY_MASK_CURRENCY_TOKENS = 0x2000
CURRENCYTOKEN_SLOT_START = 118
CURRENCYTOKEN_SLOT_END = 150
#: what MaNGOS Two sets on a letter copied from the mail (WorldSession::HandleMailCreateTextItem):
#: ITEM_DYNFLAG_READABLE | ITEM_DYNFLAG_UNK15 | ITEM_DYNFLAG_UNK16
LETTER_COPY_FLAGS = 0x00000200 | 0x00008000 | 0x00010000

NO_PLAYERBOTS = ("MaNGOS Two has no playerbot code and no such table; the rows stay in the source database "
                 "for a later playerbot port")


class OneToTwo(ExpansionStep):
    source_version = 1
    target_version = 2
    expansion = "Wrath of the Lich King"
    old_talent = "TBC talent that is no longer a talent"
    required_columns = {"mail": ("body",), "item_instance": ("text",)}
    talents_in_spells = False
    carries_guild_bank = True
    refund_subject_has_auction_id = True

    def step_rules(self) -> Dict[str, Rule]:
        source, target = self.source, self.target
        return {
            "characters": Rule(
                transform=self.characters,
                converts={"knownTitles": f"{source.known_titles} -> {target.known_titles} values",
                          "taximask": f"{source.taxi_mask} -> {target.taxi_mask} values",
                          "drunk": "0-65535 -> 0-100",
                          "equipmentCache": "renumbered and removed items",
                          "at_login": "talent reset on first login (unless --keep-talents keeps them)"},
            ),
            "item_instance": Rule(
                transform=self.item_instance,
                converts={"data": "MaNGOS One item layout -> MaNGOS Two item layout",
                          "text": "copied letters get the text of their mail"}),
            "character_inventory": Rule(
                transform=self.character_inventory,
                converts={"bag": "badges and marks of honor moved to the currency tab",
                          "slot": "badges and marks of honor moved to the currency tab"}),
            "groups": Rule(transform=self.groups, provides=("groupType",),
                           consumes={"isRaid": "groupType (raid or normal party)"}),
            "pvpstats_players": Rule(transform=self.pvpstats_player, provides=("player_guid",),
                                     consumes={"character_guid": "player_guid (renamed)"}),
            "ai_playerbot_names": Rule(
                SKIP, "MaNGOS Two keeps its own seeded name list, which has race, class and purpose per name"),
            "ai_playerbot_custom_strategy": Rule(SKIP, NO_PLAYERBOTS),
            "ai_playerbot_guild_names": Rule(SKIP, NO_PLAYERBOTS),
            "ai_playerbot_guild_tasks": Rule(SKIP, NO_PLAYERBOTS),
        }

    # ------------------------------------------------------------------ preparation

    def check_source(self, ctx: Context) -> List[Problem]:
        st = ctx.state
        st["currency_tokens"] = {
            entry: (name, int(maxcount or 0)) for entry, name, maxcount in query(
                ctx.source, f"SELECT entry, name, maxcount FROM {q(ctx.world_db)}.item_template "
                            "WHERE BagFamily & %s", (BAG_FAMILY_MASK_CURRENCY_TOKENS,))}
        st["token_stacks"] = {}      # item guid -> (entry, stack count)
        st["text_items"] = {}        # item guid -> mail id its text comes from
        return []

    def inspect_item(self, ctx: Context, guid: int, values: List[int]) -> None:
        st = ctx.state
        entry = values[item_data.OBJECT_FIELD_ENTRY]
        if entry in st["currency_tokens"]:
            st["token_stacks"][guid] = (entry, max(1, values[item_data.ITEM_FIELD_STACK_COUNT]))
        if values[item_data.M1_ITEM_TEXT_ID]:
            st["text_items"][guid] = values[item_data.M1_ITEM_TEXT_ID]

    def plan_items(self, ctx: Context) -> List[Problem]:
        return self._plan_currency(ctx)

    def _plan_currency(self, ctx: Context) -> List[Problem]:
        """Badges of Justice and marks of honor move to the currency tab, as on retail in 3.0.2.

        MaNGOS Two shows a token in the currency tab when it sits in one of the inventory slots
        118-149 (and sets the known-currency bit itself when it loads it there).  A character
        gets one stack per token: their stacks are merged, as those tokens have no stack limit
        in WotLK.  A token whose total is above its MaxCount stays where it is, as MaNGOS Two
        would refuse such a stack.
        """
        st = ctx.state
        tokens, stacks = st["currency_tokens"], st["token_stacks"]
        st["currency_move"], st["currency_merged"] = {}, {}
        if not stacks:
            return []
        removed, orphans = st["removed_items"], st["orphans"]["character_inventory"]
        per_char: Dict[int, Dict[int, List[int]]] = defaultdict(lambda: defaultdict(list))
        for chunk in _chunks(sorted(stacks)):
            for owner, item in query(ctx.source, f"SELECT guid, item FROM {ctx.src('character_inventory')} "
                                                 f"WHERE item IN ({', '.join(['%s'] * len(chunk))})", chunk):
                if item not in removed and item not in orphans:
                    per_char[owner][stacks[item][0]].append(item)

        too_many = Counter()
        owners = set()
        for owner, by_entry in per_char.items():
            slot = CURRENCYTOKEN_SLOT_START
            for entry in sorted(by_entry):
                items = sorted(by_entry[entry])
                total = sum(stacks[item][1] for item in items)
                maxcount = tokens[entry][1]
                if (maxcount > 0 and total > maxcount) or slot >= CURRENCYTOKEN_SLOT_END:
                    too_many[entry] += 1
                    continue
                st["currency_move"][items[0]] = (slot, total)
                owners.add(owner)
                for other in items[1:]:
                    st["currency_merged"][other] = items[0]
                    removed[other] = "merged into one stack in the currency tab"
                slot += 1
        st["moved_items"].update(st["currency_move"], st["currency_merged"])

        problems = []
        moved = st["currency_move"]
        if moved:
            kinds = Counter(stacks[item][0] for item in moved)
            listed = ", ".join(f"{tokens[e][0]} ({n})" for e, n in kinds.most_common(10))
            merged = len(st["currency_merged"])
            problems.append(Problem(
                "info", f"{len(owners)} characters get their badges and marks of honor in the new currency tab, "
                        f"as on retail in 3.0.2: {listed}" + (f". {merged} extra stacks are merged into them"
                                                             if merged else "")))
        if too_many:
            listed = ", ".join(f"{tokens[e][0]} ({n}x)" for e, n in too_many.most_common(5))
            problems.append(Problem(
                "info", f"{sum(too_many.values())} characters have more of a token than MaNGOS Two allows in one "
                        f"stack ({listed}); those stay in the bags"))
        return problems

    def prepare_step(self, ctx: Context) -> List[Problem]:
        return self._plan_item_texts(ctx)

    def _plan_item_texts(self, ctx: Context) -> List[Problem]:
        """Letters copied from the mail (Plain Letter): MaNGOS One shows the body of the mail whose id
        the item carries (ITEM_FIELD_ITEM_TEXT_ID); MaNGOS Two shows item_instance.text."""
        st = ctx.state
        texts = {item: mail for item, mail in st["text_items"].items() if item not in st["removed_items"]}
        st["item_texts"] = {}
        if not texts:
            return []
        bodies = {}
        mail_ids = sorted(set(texts.values()))
        for chunk in _chunks(mail_ids):
            bodies.update(query(ctx.source, f"SELECT id, body FROM {ctx.src('mail')} "
                                            f"WHERE id IN ({', '.join(['%s'] * len(chunk))})", chunk))
        st["item_texts"] = {item: bodies[mail] for item, mail in texts.items() if bodies.get(mail)}
        gone = len(texts) - len(st["item_texts"])
        text = f"{len(st['item_texts'])} copied letters get the text of their mail, where MaNGOS Two looks for it"
        if gone:
            text += (f"; {gone} have no text any more, because their mail was deleted (MaNGOS One shows "
                     "\"There is no info for this item\" for them too)")
        return [Problem("info", text)]

    # ------------------------------------------------------------------ transforms

    def convert_item(self, values: List[int]) -> Tuple[List[int], List[str]]:
        return item_data.convert_m1_to_m2(values)

    def adjust_item(self, ctx: Context, row: dict, values: List[int]) -> None:
        st = ctx.state
        guid = row["guid"]
        move = st["currency_move"].get(guid)
        if move and values[self.target.item_stack] != move[1]:
            values[self.target.item_stack] = move[1]
            ctx.note("stacks of a currency token merged into one")
        text = st["item_texts"].get(guid)
        if text and not (row["text"] or "").strip():
            row["text"] = text
            values[self.target.item_flags] |= LETTER_COPY_FLAGS
            ctx.note("copied letter: text taken from its mail")

    def convert_character(self, row: dict, ctx: Context) -> None:
        target = self.target
        row["knownTitles"], _ = packed.resize(row["knownTitles"], target.known_titles)
        row["taximask"], lost = packed.resize(row["taximask"], target.taxi_mask)
        if lost:
            ctx.note(f"flight paths beyond the {target.taxi_mask} values of a WotLK taxi mask dropped")
        drunk = int(row["drunk"] or 0)
        if drunk:
            row["drunk"] = min(M2_DRUNK_MAX, round(drunk * M2_DRUNK_MAX / M1_DRUNK_MAX))
            ctx.note("drunkenness scaled to 0-100")

    def move_item(self, row: dict, ctx: Context) -> None:
        move = ctx.state["currency_move"].get(row["item"])
        if move:
            row["bag"], row["slot"] = 0, move[0]
            ctx.note("moved to the currency tab")

    def groups(self, row: dict, ctx: Context):
        row["groupType"] = GROUPTYPE_RAID if row["isRaid"] else GROUPTYPE_NORMAL
        return row

    def pvpstats_player(self, row: dict, ctx: Context):
        row["player_guid"] = row["character_guid"]
        return row


STEP = OneToTwo()
