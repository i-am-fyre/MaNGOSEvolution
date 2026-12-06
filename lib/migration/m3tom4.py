"""MaNGOS Three (4.3.4) -> MaNGOS Four (5.4.8).

MaNGOS Four is in an early stage, and this step can only carry over what it can load.  Read
the README's MaNGOS Four section before using it.  Checked against github.com/mangosthree/server
and github.com/mangosfour/server.

What MaNGOS Four cannot take (yet), and what happens instead:

* Talents and specializations: MaNGOS Four loads no talent data (Talent.dbc and TalentTab.dbc
  are commented out in DBCStores.cpp) and has no specializations.  It would delete every
  character_talent row at login, so they are left out, together with the spells that came
  only with a talent.  Spells a primary talent tree gave (Mortal Strike for Arms) are kept:
  MaNGOS Four could not give them back.  Retail reset all talents in patch 5.0.4 as well.
* Enchantment slots: MaNGOS Four keeps 13 slots per item where its code expects 15, so slots
  13 and 14 overlap the random property and durability fields.  The third stat of an "of the
  Bear" item (and the fourth of a random suffix) has no place and is left out.  The core
  itself also reads those overlapping fields as enchantments, for every item; that is a core
  bug this tool cannot fix.

What changes like on retail in patch 5.0.4: Valor Points became Justice Points and Conquest
Points became Honor Points (above 4,000 points, the rest is paid in gold), Chef's Awards became
Epicurean's Awards, prime glyphs were removed (glyphs are reset), pet talents were replaced by
pet specializations (pet talents are reset).
"""
from __future__ import annotations

from collections import Counter, defaultdict
from typing import Dict, List, Tuple

from ..db import query
from ..engine import SKIP, Context, Rule
from ..formats import item_data, packed, player_data
from ..report import Problem
from .expansion import ExpansionStep

JUSTICE_POINTS, HONOR_POINTS, VALOR_POINTS, CONQUEST_POINTS = 395, 392, 396, 390
EPICUREANS_AWARD, CHEFS_AWARD = 81, 402
#: currency -> what it became in patch 5.0.4 (warcraft.wiki.gg Patch 5.0.4: "Valor Points have been
#: converted to Justice Points, and Conquest Points have been converted to Honor Points"; "Chef's
#: Award and Dalaran Cooking Award have been removed. Existing awards have been converted to
#: Epicurean's Award").  The wiki gives no ratio; both are point currencies, so one for one.
CONVERTED = {VALOR_POINTS: JUSTICE_POINTS, CONQUEST_POINTS: HONOR_POINTS, CHEFS_AWARD: EPICUREANS_AWARD}
#: points above 4,000 became gold: 47s per Justice Point (patch 5.0.5), 35s per Honor Point (the
#: retail rate of 4.0.3; no later one is recorded)
POINT_CAP = 4000
EXCESS_COPPER = {JUSTICE_POINTS: 4700, HONOR_POINTS: 3500}
RETAIL = "as on retail in patch 5.0.4"
DEFAULT_PRIMARY_TREES = "0 0 "
NO_TALENTS = ("MaNGOS Four does not load talents yet: it would delete every row at login "
              "(Player::_LoadTalents)")
NO_PLAYERBOTS = ("MaNGOS Four has no playerbot code and no such table; the rows stay in the source database for a "
                 "later playerbot port")


class ThreeToFour(ExpansionStep):
    source_version = 3
    target_version = 4
    expansion = "Mists of Pandaria"
    old_talent = "Cataclysm talent (MaNGOS Four has no talents yet)"
    required_columns = {"mail": ("body",), "item_instance": ("text",)}
    talents_in_spells = False
    offers_keep_talents = False
    resets_pet_talents = True
    carries_guild_bank = True
    refund_subject_has_auction_id = True
    talent_reset_text = ("Mists of Pandaria replaced the talent system, so your talents were reset. This realm "
                         "cannot offer the new talents yet.")

    def step_rules(self) -> Dict[str, Rule]:
        source, target = self.source, self.target
        return {
            "characters": Rule(
                transform=self.characters,
                converts={"exploredZones": f"{source.explored_zones} -> {target.explored_zones} values",
                          "taximask": f"{source.taxi_mask} -> {target.taxi_mask} bytes",
                          "primary_trees": "reset: MaNGOS Four has no talent trees",
                          "equipmentCache": "renumbered and removed items",
                          "at_login": "talent reset on first login"}),
            "character_talent": Rule(SKIP, NO_TALENTS),
            "character_glyphs": Rule(SKIP, f"glyphs are reset: prime glyphs were removed and the others changed "
                                           f"({RETAIL})"),
            "character_currencies": Rule(transform=self.character_currencies,
                                         converts={"id": f"Valor and Conquest Points converted ({RETAIL})",
                                                   "totalCount": "converted points added; above 4,000 paid in gold"}),
            "group_member": Rule(drops={"roles": "MaNGOS Four's group_member table has no roles column"}),
            "ai_playerbot_names": Rule(SKIP, "MaNGOS Four keeps its own seeded name list"),
            "ai_playerbot_gear": Rule(SKIP, NO_PLAYERBOTS),
            "ai_playerbot_gear_enchant": Rule(SKIP, NO_PLAYERBOTS),
            "ai_playerbot_gem": Rule(SKIP, NO_PLAYERBOTS),
            "ai_playerbot_glyph": Rule(SKIP, NO_PLAYERBOTS),
            "ai_playerbot_guild_names": Rule(SKIP, NO_PLAYERBOTS),
            "ai_playerbot_guild_tasks": Rule(SKIP, NO_PLAYERBOTS),
            "character_cuf_profiles": Rule(SKIP, "MaNGOS Four has no such table: raid frame profiles start fresh"),
        }

    # ------------------------------------------------------------------ preparation

    def check_source(self, ctx: Context) -> List[Problem]:
        st = ctx.state
        st["glyph_owners"] = set()
        if "character_glyphs" in ctx.source_schema:
            st["glyph_owners"] = {guid for (guid,) in query(
                ctx.source, f"SELECT DISTINCT guid FROM {ctx.src('character_glyphs')}")}
        return [Problem(
            "warning", "MaNGOS Four is in an early stage. It has no talents or specializations yet, so every talent "
                       "is left out; its items keep 13 enchantment slots where its own code uses 15. Read the "
                       "MaNGOS Four section of the README before you open the realm.")]

    def prepare_step(self, ctx: Context) -> List[Problem]:
        return self._plan_currencies(ctx)

    def _plan_currencies(self, ctx: Context) -> List[Problem]:
        st = ctx.state
        old = player_data.client_currencies(self.source.version)
        new = player_data.client_currencies(self.target.version)
        rows = query(ctx.source, f"SELECT guid, id, totalCount FROM {ctx.src('character_currencies')}")
        totals: Dict[int, Counter] = defaultdict(Counter)        # guid -> currency -> amount (as stored)
        present = set()
        converted = Counter()
        st["currencies_unknown"] = set()
        for guid, currency_id, amount in rows:
            present.add((guid, currency_id))
            if currency_id not in new:
                st["currencies_unknown"].add(currency_id)
                continue
            into = CONVERTED.get(currency_id, currency_id)
            amount = int(amount or 0)
            if into != currency_id:
                amount = amount * new[into].precision // old[currency_id].precision
                converted[currency_id] += 1
            totals[guid][into] += amount

        st["currency_totals"] = {}       # guid -> {currency: amount} for the currencies conversions touched
        st["currency_missing"] = {}      # guid -> {currency: amount} rows to add (the character had none)
        st["currency_gold"] = Counter()
        st["currency_letter"] = {}       # guid -> (justice, honor, copper)
        capped = 0
        for guid, by_id in totals.items():
            touched = {CONVERTED[c] for c in CONVERTED if (guid, c) in present}
            for currency_id in (JUSTICE_POINTS, HONOR_POINTS):
                cap = POINT_CAP * new[currency_id].precision
                if by_id.get(currency_id, 0) > cap:
                    excess = by_id[currency_id] - cap
                    st["currency_gold"][guid] += excess * EXCESS_COPPER[currency_id] // new[currency_id].precision
                    by_id[currency_id] = cap
                    touched.add(currency_id)
                    capped += 1
            if not touched:
                continue
            st["currency_totals"][guid] = {c: by_id[c] for c in touched}
            st["currency_missing"][guid] = {c: by_id[c] for c in touched if (guid, c) not in present and by_id[c]}
            st["currency_letter"][guid] = (by_id.get(JUSTICE_POINTS, 0) // new[JUSTICE_POINTS].precision,
                                           by_id.get(HONOR_POINTS, 0) // new[HONOR_POINTS].precision,
                                           st["currency_gold"][guid])
        problems = []
        if converted or capped:
            text = (f"{len(st['currency_letter'])} characters have currencies that changed {RETAIL}: "
                    + ", ".join(f"{old[c].name} of {n} characters became {new[CONVERTED[c]].name}"
                                for c, n in converted.items()))
            if capped:
                text += (f". {capped} totals are above the cap of {POINT_CAP:,} points; the rest is paid in gold "
                         "(47s per Justice Point, 35s per Honor Point)")
            problems.append(Problem("info", text))
        if st["currencies_unknown"]:
            problems.append(Problem("warning", f"currencies {sorted(st['currencies_unknown'])} do not exist in "
                                               f"{self.target.client}; they are left out"))
        return problems

    # ------------------------------------------------------------------ transforms

    def convert_item(self, values: List[int]) -> Tuple[List[int], List[str]]:
        return item_data.convert_m3_to_m4(values)

    def convert_character(self, row: dict, ctx: Context) -> None:
        target = self.target
        row["exploredZones"], _ = packed.resize(row["exploredZones"], target.explored_zones)
        row["taximask"], _ = packed.resize(row["taximask"], target.taxi_mask)
        if (row["primary_trees"] or "").split() not in ([], ["0"], ["0", "0"]):
            row["primary_trees"] = DEFAULT_PRIMARY_TREES
            ctx.note("primary talent tree cleared: MaNGOS Four has no talent trees")

    def character_currencies(self, row: dict, ctx: Context):
        st = ctx.state
        guid, currency_id = row["guid"], row["id"]
        if currency_id in st["currencies_unknown"]:
            return ctx.drop(f"currency does not exist in {self.target.client}", (guid, currency_id))
        if currency_id in CONVERTED:
            return ctx.drop(f"converted into currency {CONVERTED[currency_id]} ({RETAIL})", (guid, currency_id))
        total = st["currency_totals"].get(guid, {}).get(currency_id)
        if total is not None and total != row["totalCount"]:
            row["totalCount"] = total
            ctx.note(f"converted points added, or points above {POINT_CAP:,} paid in gold ({RETAIL})")
        return row

    # ------------------------------------------------------------------ after the copy

    def letter_parts(self, ctx: Context, guid: int) -> List[str]:
        st = ctx.state
        parts = []
        converted = st["currency_letter"].get(guid)
        if converted:
            justice, honor, copper = converted
            points = [f"{n:,} {name}" for n, name in ((justice, "Justice Points"), (honor, "Honor Points")) if n]
            text = ("Valor Points became Justice Points and Conquest Points became Honor Points, as on retail when "
                    "Mists of Pandaria arrived" + (f": you now have {' and '.join(points)}." if points else "."))
            if copper:
                text += (f" Points above the cap of {POINT_CAP:,} were paid in gold: {copper // 10000}g "
                         f"{copper // 100 % 100}s {copper % 100}c is attached to this letter.")
            parts.append(text)
        if guid in st["glyph_owners"]:
            parts.append("Mists of Pandaria removed prime glyphs and changed the others, so your glyphs were "
                         "removed. Choose them again in your talent pane.")
        return parts + super().letter_parts(ctx, guid)

    def letter_money(self, ctx: Context, guid: int) -> int:
        return ctx.state["currency_gold"].get(guid, 0)

    def finalize(self, ctx: Context) -> None:
        super().finalize(ctx)
        rows = [(guid, cid, amount, 0, 0, 0) for guid, by_id in sorted(ctx.state["currency_missing"].items())
                if guid in ctx.state["class"] for cid, amount in sorted(by_id.items())]
        if not rows:
            return
        cur = ctx.target.cursor()
        cur.executemany(f"INSERT INTO {ctx.dst('character_currencies')} "
                        "(guid, id, totalCount, weekCount, seasonCount, flags) VALUES (%s, %s, %s, %s, %s, %s)", rows)
        cur.close()
        result = ctx.report.table("character_currencies")
        result.added += len(rows)
        result.notes[f"converted currency the character did not have yet ({RETAIL})"] += len(rows)


STEP = ThreeToFour()
