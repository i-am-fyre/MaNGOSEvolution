"""MaNGOS Zero (1.12.1) -> MaNGOS One (2.4.3).

Tables not listed in the rules are copied as they are (the columns both versions share; new
columns get their defaults).  What every expansion step does (items, talents, letters, ...) is
in expansion.py; this module adds what is special about vanilla -> TBC.  Everything was checked
against the source of both cores (github.com/mangoszero/server and github.com/mangosone/server).
"""
from __future__ import annotations

from typing import Dict, List, Tuple

from ..db import query
from ..engine import FOLD, REPLACE, SKIP, Context, Rule
from ..formats import item_data, packed, player_data
from ..report import Problem
from .expansion import ExpansionStep

#: petition.type of a guild charter in MaNGOS One (WorldHandlers/PetitionsHandler.cpp);
#: MaNGOS Zero only has guild charters, so every petition gets this type.
GUILD_CHARTER = 9
#: every guild rank right MaNGOS Zero defines (GuildRankRights in Guild.h).  Its GR_RIGHT_ALL
#: also sets bits that MaNGOS One uses for guild bank withdrawals, so non-leader ranks are
#: masked to keep them from inheriting bank rights nobody granted.
M0_GUILD_RIGHTS = 0x0001F1FF
#: ai_playerbot_names.name shrank from varchar(13) to varchar(12)
PLAYERBOT_NAME_MAX = 12

# MaNGOS Zero auction escrow (AuctionHouseBot/CustodyLedger.h, modules/AhWorker/Journal.h)
CUSTODY_RESERVED = 0
CUSTODY_ROLE_PROCEEDS = 2
CUSTODY_ROLE_RESOLUTION = 4
JOURNAL_IN_FLIGHT = (2, 4, 5)    # RESOLVING, CANCEL_PREPARED, INTENT_PENDING


class ZeroToOne(ExpansionStep):
    source_version = 0
    target_version = 1
    expansion = "The Burning Crusade"
    old_talent = "vanilla talent that is no longer a talent"

    def step_rules(self) -> Dict[str, Rule]:
        source, target = self.source, self.target
        return {
            "characters": Rule(
                transform=self.characters,
                provides=("knownTitles", "chosenTitle", "totalKills"),
                consumes={"honor_highest_rank": "PvP rank titles (knownTitles)",
                          "stored_honorable_kills": "totalKills"},
                converts={"exploredZones": f"{source.explored_zones} -> {target.explored_zones} values",
                          "taximask": f"{source.taxi_mask} -> {target.taxi_mask} values",
                          "equipmentCache": "renumbered and removed items",
                          "at_login": "talent reset on first login (unless --keep-talents keeps them)"},
            ),
            "character_inventory": Rule(transform=self.character_inventory,
                                        converts={"slot": "bank bag, buyback and keyring slots shifted"}),
            "petition": Rule(transform=self.petition, provides=("type",)),
            "petition_sign": Rule(transform=self.petition, provides=("type",)),
            "guild_rank": Rule(transform=self.guild_rank),
            "ai_playerbot_names": Rule(
                action=REPLACE, transform=self.playerbot_name,
                reason="the new core's seeded name list is replaced by the old realm's"),
            "character_honor_cp": Rule(FOLD, "lifetime honorable kills were added to characters.totalKills"),
            "custody_ledger": Rule(
                SKIP, "MaNGOS Zero auction escrow bookkeeping (the auctions themselves are copied)"),
            "ah_worker_journal": Rule(SKIP, "MaNGOS Zero auction service journal"),
            "warden_action": Rule(SKIP, "not used by MaNGOS Zero any more (its database update "
                                        "Rel22_05_004 removes the table)"),
        }

    # ------------------------------------------------------------------ preparation

    def check_source(self, ctx: Context) -> List[Problem]:
        problems = self._check_escrow(ctx, set(ctx.source_schema))
        st = ctx.state
        conn = ctx.source
        chars = query(conn, f"SELECT guid, race, honor_highest_rank FROM {ctx.src('characters')}")
        factionless = [guid for guid, race, rank in chars
                       if rank > player_data.NEGATIVE_HONOR_RANK_COUNT
                       and race not in player_data.ALLIANCE_RACES | player_data.HORDE_RACES]
        if factionless:
            problems.append(Problem("warning", f"{len(factionless)} ranked characters have a race that is "
                                               f"neither Alliance nor Horde; they get no PvP title"))

        st["honor_kills"] = {}
        if "character_honor_cp" in ctx.source_schema:
            # an honorable kill is a type 1 entry against a unit (3) or player (4)
            # (Player::UpdateHonorFields, HonorCP::isKill in MaNGOS Zero)
            st["honor_kills"] = {guid: int(n) for guid, n in query(
                conn, f"SELECT guid, COUNT(*) FROM {ctx.src('character_honor_cp')} "
                      "WHERE type = 1 AND victim_type IN (3, 4) GROUP BY guid")}
        st["guild_master_rank"] = dict(query(
            conn, f"SELECT guildid, MIN(rid) FROM {ctx.src('guild_rank')} GROUP BY guildid"))
        return problems

    def _check_escrow(self, ctx: Context, tables) -> List[Problem]:
        problems = []
        if "custody_ledger" in tables:
            # Deposits, bids and items reserved for an auction that still exists are settled
            # by MaNGOS One the normal way, because the auction row carries them.  Gold or
            # items held for auctions that already ended would be lost.
            stuck = query(ctx.source,
                          f"SELECT COUNT(*) FROM {ctx.src('custody_ledger')} c "
                          f"LEFT JOIN {ctx.src('auction')} a ON a.id = c.auction_id "
                          "WHERE c.state = %s AND (c.role IN (%s, %s) OR a.id IS NULL)",
                          (CUSTODY_RESERVED, CUSTODY_ROLE_PROCEEDS, CUSTODY_ROLE_RESOLUTION))[0][0]
            if stuck:
                problems.append(Problem(
                    "error", f"{stuck} auction escrow entries still hold gold or items for auctions that "
                             "have ended. Run the MaNGOS Zero server until they are delivered (or use its "
                             "`ah repair` console command), then try again."))
        if "ah_worker_journal" in tables:
            busy = query(ctx.source, f"SELECT COUNT(*) FROM {ctx.src('ah_worker_journal')} WHERE state IN "
                                     f"({', '.join(['%s'] * len(JOURNAL_IN_FLIGHT))})", JOURNAL_IN_FLIGHT)[0][0]
            if busy:
                problems.append(Problem(
                    "error", f"the MaNGOS Zero auction service has {busy} unfinished operations. Let the "
                             "server finish them, then try again."))
        return problems

    # ------------------------------------------------------------------ transforms

    def convert_item(self, values: List[int]) -> Tuple[List[int], List[str]]:
        return item_data.convert_m0_to_m1(values)

    def convert_character(self, row: dict, ctx: Context) -> None:
        try:
            titles = player_data.pvp_rank_titles(row["honor_highest_rank"], row["race"], ctx.options.all_rank_titles)
        except ValueError:
            titles = []
        if titles:
            ctx.note("PvP rank turned into titles")
        row["knownTitles"] = player_data.known_titles(titles, self.target.known_titles)
        row["chosenTitle"] = 0
        row["totalKills"] = int(row["stored_honorable_kills"] or 0) + ctx.state["honor_kills"].get(row["guid"], 0)
        row["exploredZones"], _ = packed.resize(row["exploredZones"], self.target.explored_zones)
        row["taximask"], _ = packed.resize(row["taximask"], self.target.taxi_mask)

    def move_item(self, row: dict, ctx: Context) -> None:
        if not row["bag"]:
            slot = item_data.m0_to_m1_slot(row["slot"])
            if slot != row["slot"]:
                row["slot"] = slot
                ctx.note("moved to the matching bank bag, buyback or keyring slot of the bigger TBC bank")

    def petition(self, row: dict, ctx: Context):
        row["type"] = GUILD_CHARTER
        return row

    def guild_rank(self, row: dict, ctx: Context):
        if row["rid"] != ctx.state["guild_master_rank"].get(row["guildid"]):
            masked = int(row["rights"]) & M0_GUILD_RIGHTS
            if masked != row["rights"]:
                row["rights"] = masked
                ctx.note("guild bank rights not granted (the guild master can grant them)")
        return row

    def playerbot_name(self, row: dict, ctx: Context):
        if len(row["name"]) > PLAYERBOT_NAME_MAX:
            return ctx.drop(f"name longer than {PLAYERBOT_NAME_MAX} characters", row["name"])
        return row


STEP = ZeroToOne()
