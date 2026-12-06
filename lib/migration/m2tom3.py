"""MaNGOS Two (3.3.5a) -> MaNGOS Three (4.3.4).

Tables not listed in the rules are copied as they are (the columns both versions share; new
columns get their defaults).  What every expansion step does (items, talents, letters, ...) is
in expansion.py; this module adds what is special about WotLK -> Cataclysm.  Everything was
checked against the source of both cores (github.com/mangostwo/server, github.com/mangosthree/server).

What changes, and what retail did when patch 4.0.1 arrived:

* Badges, emblems and marks of honor became currencies: Emblems of Triumph and Frost turned
  into Justice Points, PvP tokens and the old honor and arena points into the new Honor Points,
  older badges and emblems into gold.  MaNGOS Three keeps currencies in character_currencies
  (CurrencyMgr) and has no currency tab slots any more.
* The keyring is gone (4.2): MaNGOS Three neither loads nor mails an item at an inventory slot
  of 86 or higher, so keys there would vanish.  They are mailed to their owners.
* Talents were redesigned (31-point trees, a primary tree): every talent is reset, and pet
  talents too.  Glyphs changed (prime, major, minor): they are reset.
* Most spell ranks were removed: a character keeps the one rank that remains.
* Only guild charters remain (MaNGOS Three's petition table has no type column).
"""
from __future__ import annotations

from collections import Counter, defaultdict
from typing import Dict, List, Tuple

from ..db import q, query
from ..engine import SKIP, Context, Rule
from ..formats import item_data, packed, player_data
from ..report import Problem
from .expansion import ExpansionStep, _chunks

# --- the retail conversion of patch 4.0.1 (warcraft.wiki.gg: Patch 4.0.1, Justice Points,
# Honor Points).  Rates are in thousandths of a point, gold in copper.
JUSTICE_POINTS = 395
HONOR_POINTS = 392
#: "JP = 11.58 * (EoT + EoF)"
JUSTICE_TOKENS = {47241: 11580, 49426: 11580}           # Emblem of Triumph, Emblem of Frost
#: the conversion table of the Honor Points page
HONOR_TOKENS = {
    20558: 2976, 20559: 2976, 20560: 2976, 29024: 2976, 42425: 2976, 47395: 2976,   # battleground marks
    43589: 19080,                                       # Wintergrasp Mark of Honor
    43228: 1600,                                        # Stone Keeper's Shard
    37836: 3000,                                        # Venture Coin
}
HONOR_PER_OLD_HONOR = 24                                # 0.024
HONOR_PER_ARENA_POINT = 850                             # 0.85
#: "converted to gold ... 5 gold 50 silver per emblem", "1 gold 83 silver 30 copper per badge"
GOLD_TOKENS = {29434: 18330, 40752: 55000, 40753: 55000, 45624: 55000}  # Badge of Justice, Emblems of
#                                                       # Heroism, Valor, Conquest
#: "Other, specific currencies such as Champion's Seals were not converted": they stay what they
#: are, as a currency of MaNGOS Three (CurrencyTypes.dbc of 4.3.4)
SAME_CURRENCY = {44990: 241, 41596: 61, 43016: 81}      # Champion's Seal, Dalaran Jewelcrafter's Token,
#                                                       # Dalaran Cooking Award
#: points above the cap (4,000) became gold: 47s 50c per Justice Point (4.0.3a), 35s per Honor
#: Point (4.0.3).  MaNGOS Three would cut them off at the cap when it loads them.
EXCESS_COPPER = {JUSTICE_POINTS: 4750, HONOR_POINTS: 3500}
TOKEN_ENTRIES = set(JUSTICE_TOKENS) | set(HONOR_TOKENS) | set(GOLD_TOKENS) | set(SAME_CURRENCY)

#: M2 inventory slots MaNGOS Three no longer has (Player.h of MaNGOS Two)
KEYRING_SLOT_START, CURRENCYTOKEN_SLOT_START = 86, 118
GUILD_CHARTER = 9           # petition.type in MaNGOS Two; arena charters are 2, 3 and 5
RETAIL = "as on retail in patch 4.0.1"


class TwoToThree(ExpansionStep):
    source_version = 2
    target_version = 3
    expansion = "Cataclysm"
    old_talent = "WotLK talent that is no longer a talent"
    required_columns = {"mail": ("body",), "item_instance": ("text",)}
    talents_in_spells = False
    offers_keep_talents = False
    resets_pet_talents = True
    carries_guild_bank = True
    refund_subject_has_auction_id = True

    def step_rules(self) -> Dict[str, Rule]:
        source, target = self.source, self.target
        return {
            "characters": Rule(
                transform=self.characters,
                consumes={"totalHonorPoints": f"Honor Points in character_currencies (x0.024, {RETAIL})",
                          "arenaPoints": f"Honor Points in character_currencies (x0.85, {RETAIL})"},
                drops={"todayHonorPoints": "Cataclysm has no daily honor statistics",
                       "yesterdayHonorPoints": "Cataclysm has no daily honor statistics",
                       "knownCurrencies": "MaNGOS Three knows a character's currencies from character_currencies",
                       "ammoId": "ammunition has no slot in Cataclysm",
                       "power6": "MaNGOS Three stores five power values",
                       "power7": "MaNGOS Three stores five power values"},
                converts={"knownTitles": f"{source.known_titles} -> {target.known_titles} values",
                          "exploredZones": f"{source.explored_zones} -> {target.explored_zones} values",
                          "taximask": f"{source.taxi_mask} 32-bit words -> {target.taxi_mask} bytes",
                          "equipmentCache": "renumbered and removed items",
                          "at_login": "talent reset on first login"}),
            "character_inventory": Rule(transform=self.character_inventory),
            "character_talent": Rule(SKIP, f"talents are reset: Cataclysm redesigned the talent trees ({RETAIL})"),
            "character_glyphs": Rule(SKIP, "glyphs are reset: Cataclysm changed the glyph slots (prime, major "
                                           "and minor glyphs)"),
            "character_stats": Rule(drops={"maxpower6": "MaNGOS Three stores five power values",
                                           "maxpower7": "MaNGOS Three stores five power values"}),
            "character_pet": Rule(drops={"curhappiness": "hunter pets have no happiness in Cataclysm"}),
            "character_battleground_random": Rule(SKIP, "the daily random battleground bonus starts fresh"),
            "petition": Rule(transform=self.petition, drops={"type": "only guild charters remain"}),
            "petition_sign": Rule(transform=self.petition, drops={"type": "only guild charters remain"}),
            "pvpstats_players": Rule(transform=self.pvpstats_player, provides=("character_guid",),
                                     consumes={"player_guid": "character_guid (renamed)"}),
            "pvpstats_battlegrounds": Rule(SKIP, "MaNGOS Three's character database has no such table"),
            "ai_playerbot_names": Rule(
                SKIP, "MaNGOS Three keeps its own seeded name list, which has race, class and purpose per name"),
        }

    # ------------------------------------------------------------------ preparation

    def check_source(self, ctx: Context) -> List[Problem]:
        st = ctx.state
        st["token_stacks"] = {}      # item guid -> (entry, stack count) of tokens that become currency or gold
        st["glyph_owners"] = set()
        if "character_glyphs" in ctx.source_schema:
            st["glyph_owners"] = {guid for (guid,) in query(
                ctx.source, f"SELECT DISTINCT guid FROM {ctx.src('character_glyphs')}")}
        return []

    def inspect_item(self, ctx: Context, guid: int, values: List[int]) -> None:
        entry = values[self.source.item_entry]
        if entry in TOKEN_ENTRIES:
            ctx.state["token_stacks"][guid] = (entry, max(1, values[self.source.item_stack]))

    def plan_items(self, ctx: Context) -> List[Problem]:
        problems = self._plan_currencies(ctx)
        problems += self._plan_lost_slots(ctx)
        return problems

    def _plan_currencies(self, ctx: Context) -> List[Problem]:
        """Tokens and points become Cataclysm currencies or gold, at retail's rates.

        Tokens a character carries (currency tab, bags or bank) are converted; tokens in the
        mail, the auction house or a guild bank stay items (MaNGOS Three still has them).
        """
        st = ctx.state
        currencies = player_data.client_currencies(self.target.version)
        removed, orphans = st["removed_items"], st["orphans"]["character_inventory"]
        stacks = st["token_stacks"]
        thousandths: Dict[int, Counter] = defaultdict(Counter)    # guid -> currency -> 1/1000 points
        counts: Dict[int, Counter] = defaultdict(Counter)         # guid -> currency -> amount (no precision)
        gold: Counter = Counter()                                 # guid -> copper
        tokens: Counter = Counter()                               # entry -> items converted
        for chunk in _chunks(sorted(stacks)):
            for owner, item in query(ctx.source, f"SELECT guid, item FROM {ctx.src('character_inventory')} "
                                                 f"WHERE item IN ({', '.join(['%s'] * len(chunk))})", chunk):
                if item in removed or item in orphans or owner not in st["class"]:
                    continue
                entry, count = stacks[item]
                if entry in JUSTICE_TOKENS:
                    thousandths[owner][JUSTICE_POINTS] += JUSTICE_TOKENS[entry] * count
                    what = "Justice Points"
                elif entry in HONOR_TOKENS:
                    thousandths[owner][HONOR_POINTS] += HONOR_TOKENS[entry] * count
                    what = "Honor Points"
                elif entry in GOLD_TOKENS:
                    gold[owner] += GOLD_TOKENS[entry] * count
                    what = "gold"
                else:
                    counts[owner][SAME_CURRENCY[entry]] += count
                    what = f"the currency {currencies[SAME_CURRENCY[entry]].name}"
                removed[item] = f"converted into {what} ({RETAIL})"
                tokens[entry] += count
        for guid, honor, arena in query(ctx.source, f"SELECT guid, totalHonorPoints, arenaPoints "
                                                    f"FROM {ctx.src('characters')}"):
            points = int(honor or 0) * HONOR_PER_OLD_HONOR + int(arena or 0) * HONOR_PER_ARENA_POINT
            if points:
                thousandths[guid][HONOR_POINTS] += points

        st["currency_rows"] = {}      # guid -> {currency id: amount as MaNGOS Three stores it}
        st["currency_gold"] = gold
        st["currency_letter"] = {}    # guid -> (justice, honor, copper from tokens, copper above the cap)
        capped = Counter()
        for guid in sorted(set(thousandths) | set(counts) | set(gold)):
            rows = dict(counts.get(guid, {}))
            excess_copper = 0
            shown = {}
            for currency_id, amount in thousandths.get(guid, {}).items():
                currency = currencies[currency_id]
                stored = amount * currency.precision // 1000
                if currency.total_cap and stored > currency.total_cap:
                    excess_copper += (stored - currency.total_cap) * EXCESS_COPPER[currency_id] // currency.precision
                    stored = currency.total_cap
                    capped[currency_id] += 1
                if stored:
                    rows[currency_id] = stored
                shown[currency_id] = stored // currency.precision
            gold[guid] += excess_copper
            if rows:
                st["currency_rows"][guid] = rows
            st["currency_letter"][guid] = (shown.get(JUSTICE_POINTS, 0), shown.get(HONOR_POINTS, 0),
                                           gold[guid] - excess_copper, excess_copper)

        if not st["currency_letter"]:
            return []
        names = {e: n for e, n in query(ctx.source, f"SELECT entry, name FROM {q(ctx.world_db)}.item_template "
                                                    f"WHERE entry IN ({', '.join(str(e) for e in TOKEN_ENTRIES)})")}
        listed = ", ".join(f"{names.get(e, f'item {e}')} ({n})" for e, n in tokens.most_common(8))
        money = sum(gold.values())
        text = (f"{len(st['currency_letter'])} characters get their tokens and points converted {RETAIL}: "
                f"{sum(1 for r in st['currency_rows'].values() if JUSTICE_POINTS in r)} characters get Justice "
                f"Points, {sum(1 for r in st['currency_rows'].values() if HONOR_POINTS in r)} Honor Points and "
                f"{sum(1 for g in gold.values() if g)} gold ({money // 10000}g in all, attached to their letters)")
        if tokens:
            text += f"; tokens converted: {listed}"
        if capped:
            text += (f". {sum(capped.values())} totals were above the cap of 4,000 points; the rest is paid in gold "
                     "(47s 50c per Justice Point, 35s per Honor Point, as retail did in patch 4.0.3)")
        return [Problem("info", text)]

    def _plan_lost_slots(self, ctx: Context) -> List[Problem]:
        """Items on the keyring or in the currency tab: MaNGOS Three has neither (its inventory ends at
        slot 86) and would leave them unloaded forever, so they are mailed to their owners."""
        st = ctx.state
        removed, orphans = st["removed_items"], st["orphans"]["character_inventory"]
        mailed = st["mailed_items"]
        keys = tokens = 0
        owners = set()
        for owner, item, slot in query(ctx.source, f"SELECT guid, item, slot FROM {ctx.src('character_inventory')} "
                                                   "WHERE bag = 0 AND slot >= %s", (self.target.player_slot_end,)):
            if item in removed or item in orphans:
                continue
            if owner not in st["class"]:
                removed[item] = "belongs to a deleted character, at an inventory slot MaNGOS Three does not have"
                continue
            owners.add(owner)
            if slot < CURRENCYTOKEN_SLOT_START:
                mailed[item] = "the keyring is gone in Cataclysm"
                keys += 1
            else:
                mailed[item] = "the currency tab holds no items in Cataclysm"
                tokens += 1
        st["moved_items"].update(mailed)
        if not mailed:
            return []
        return [Problem("info", f"{keys} keys on keyrings and {tokens} other items in the currency tab are mailed to "
                                f"their owners ({len(owners)} characters): MaNGOS Three has neither and would never "
                                "load them")]

    def prepare_step(self, ctx: Context) -> List[Problem]:
        st = ctx.state
        if "petition" not in ctx.source_schema:
            st["arena_charters"] = set()
            return []
        st["arena_charters"] = {guid for (guid,) in query(
            ctx.source, f"SELECT petitionguid FROM {ctx.src('petition')} WHERE type <> %s", (GUILD_CHARTER,))}
        if not st["arena_charters"]:
            return []
        return [Problem("info", f"{len(st['arena_charters'])} arena team charters are left out with their signatures: "
                                "MaNGOS Three only has guild charters. The charter items stay with their owners.")]

    # ------------------------------------------------------------------ transforms

    def convert_item(self, values: List[int]) -> Tuple[List[int], List[str]]:
        return item_data.convert_m2_to_m3(values)

    def convert_character(self, row: dict, ctx: Context) -> None:
        target = self.target
        row["knownTitles"], _ = packed.resize(row["knownTitles"], target.known_titles)
        row["exploredZones"], _ = packed.resize(row["exploredZones"], target.explored_zones)
        row["taximask"], lost = packed.words_to_bytes(row["taximask"], target.taxi_mask)
        if lost:
            ctx.note(f"flight paths beyond the {target.taxi_mask} bytes of a Cataclysm taxi mask dropped")

    def petition(self, row: dict, ctx: Context):
        if row["petitionguid"] in ctx.state["arena_charters"]:
            return ctx.drop("arena team charter: MaNGOS Three only has guild charters", row["petitionguid"])
        return row

    def pvpstats_player(self, row: dict, ctx: Context):
        row["character_guid"] = row["player_guid"]
        return row

    # ------------------------------------------------------------------ after the copy

    def letter_parts(self, ctx: Context, guid: int) -> List[str]:
        st = ctx.state
        parts = []
        converted = st["currency_letter"].get(guid)
        if converted:
            justice, honor, token_copper, excess_copper = converted
            points = [f"{n:,} {name}" for n, name in ((justice, "Justice Points"), (honor, "Honor Points")) if n]
            text = "Your badges, emblems and marks of honor were converted, as on retail when Cataclysm arrived"
            text += f": you now have {' and '.join(points)}." if points else "."
            money = []
            if token_copper:
                money.append("older badges and emblems became gold")
            if excess_copper:
                money.append("points above the cap of 4,000 were paid out in gold")
            if money:
                total = token_copper + excess_copper
                text += (f" {', and '.join(money).capitalize()}: {total // 10000}g {total // 100 % 100}s "
                         f"{total % 100}c is attached to this letter.")
            if any(c not in (JUSTICE_POINTS, HONOR_POINTS) for c in st["currency_rows"].get(guid, {})):
                text += " Champion's Seals and the Dalaran awards are currencies now; find them in your currency tab."
            parts.append(text)
        if guid in st["glyph_owners"]:
            parts.append("Cataclysm changed the glyph system, so your glyphs were removed. Choose them again in the "
                         "glyph tab of your talent pane.")
        return parts + super().letter_parts(ctx, guid)

    def letter_money(self, ctx: Context, guid: int) -> int:
        return ctx.state["currency_gold"].get(guid, 0)

    def item_mail_text(self, ctx: Context, guid: int) -> Tuple[str, str]:
        return ("Your keys and tokens",
                "The keyring is gone in Cataclysm, and the currency tab no longer holds items. What was there is "
                "attached to this letter.")

    def finalize(self, ctx: Context) -> None:
        super().finalize(ctx)
        rows = [(guid, cid, amount, 0, 0, 0) for guid, by_id in sorted(ctx.state["currency_rows"].items())
                if guid in ctx.state["class"] for cid, amount in sorted(by_id.items())]
        if not rows:
            return
        cur = ctx.target.cursor()
        cur.executemany(f"INSERT INTO {ctx.dst('character_currencies')} "
                        "(guid, id, totalCount, weekCount, seasonCount, flags) VALUES (%s, %s, %s, %s, %s, %s)", rows)
        cur.close()
        result = ctx.report.table("character_currencies")
        result.added += len(rows)
        result.notes[f"tokens and points converted {RETAIL}"] += len(rows)


STEP = TwoToThree()
