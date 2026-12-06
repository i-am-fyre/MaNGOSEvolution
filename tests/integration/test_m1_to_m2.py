"""End to end: build a small MaNGOS One character DB, migrate it to MaNGOS Two, check everything."""
import json
import os
from contextlib import contextmanager

import pytest

from lib.db import connect, databases, q, query
from lib.engine import Options
from lib.formats import item_data, packed
from lib.runner import UI, RunConfig, run

from .helpers import Inserter, create_db, drop_db, new_name, requires_db, settings, world_db

pytestmark = [pytest.mark.integration, requires_db,
              pytest.mark.skipif(not os.environ.get("MEVO_DB_REPO_2"), reason="set MEVO_DB_REPO_2")]

HUMAN = 1
WARRIOR, PALADIN, ROGUE, PRIEST = 1, 2, 4, 5
HEARTHSTONE, TRAVELERS_BACKPACK, RANDOM_ITEM, PLAIN_LETTER = 6948, 4500, 9800, 8383
WSG_MARK, BADGE_OF_JUSTICE = 20558, 29434                 # currency tokens in WotLK
GRIMOIRE, GRIMOIRE_PRICE = 16324, 2500                     # Grimoire of Blood Pact (Rank 4): not in mangos2
MORTAL_STRIKE, MORTAL_STRIKE_2, MORTAL_STRIKE_3 = 12294, 21551, 21552
IMPROVED_HEROIC_STRIKE_3, CRUELTY_5 = 12664, 12856        # tier 0 talents in both trees
IMPROVED_DISARM_3 = 12807                                  # TBC talent, gone in WotLK
HEROIC_STRIKE, BLESSING_OF_KINGS = 78, 20217               # a normal spell; a talent that became one
FADE_3, FADE = 9578, 586                                   # WotLK merged the ranks of Fade
POISONS, SWORDS = 40, 43                                   # skills: gone in 3.3.5a; still there
ACTION_SPELL = 0x00
TITLES = "4 0 "
TAXI = "1 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 "


def m1_item(guid, entry, owner, bag_slots=0, enchants=None, random_property=0, count=1, text_id=0,
            durability=(0, 0)):
    values = [0] * (item_data.M1_BAG_VALUES if bag_slots else item_data.M1_ITEM_VALUES)
    values[0], values[1], values[2], values[3], values[4] = guid, 0x40000000, 7 if bag_slots else 3, entry, 1065353216
    values[6], values[8], values[14] = owner, owner, count
    for slot, enchant in (enchants or {}).items():
        values[22 + slot * 3:25 + slot * 3] = list(enchant)
    values[56], values[57] = random_property, text_id
    values[58], values[59] = durability
    if bag_slots:
        values[60] = bag_slots
    return packed.dump(values)


def m0_item(guid, entry, owner):
    values = [0] * item_data.M0_ITEM_VALUES
    values[0], values[1], values[2], values[3], values[4] = guid, 0x40000000, 3, entry, 1065353216
    values[6], values[8], values[14] = owner, owner, 1
    return packed.dump(values)


def equipment_cache(**slots):
    values = [0] * 38
    for slot, entry in slots.items():
        values[int(slot[1:]) * 2] = entry
    return packed.dump(values)


def build_source(db: str) -> None:
    conn = connect(settings(), db)
    add = Inserter(conn, db)
    for guid, name, cls, level, m in ((1, "Arms", WARRIOR, 70, 0), (2, "Bot", WARRIOR, 70, 0),
                                      (3, "Kings", PALADIN, 60, 0), (4, "Fader", PRIEST, 40, 0),
                                      (5, "Raider", ROGUE, 70, 532)):
        add("characters", guid=guid, account=guid, name=name, race=HUMAN, **{"class": cls}, level=level, map=m,
            position_x=-8949.95, position_y=-132.493, position_z=83.5312, zone=12, knownTitles=TITLES,
            taximask=TAXI, exploredZones="0 " * 128, drunk=32768 if guid == 1 else 0,
            equipmentCache=equipment_cache(s0=GRIMOIRE, s15=HEARTHSTONE) if guid == 1 else "")
        add("character_homebind", guid=guid, map=0, zone=1519, position_x=-8913.23, position_y=554.633,
            position_z=93.7944)

    for guid, spell in ((1, MORTAL_STRIKE), (1, MORTAL_STRIKE_2), (1, IMPROVED_DISARM_3), (1, HEROIC_STRIKE),
                        (1, IMPROVED_HEROIC_STRIKE_3), (1, CRUELTY_5), (2, MORTAL_STRIKE_3), (2, HEROIC_STRIKE),
                        (3, BLESSING_OF_KINGS), (4, FADE_3)):
        add("character_spell", guid=guid, spell=spell, active=1, disabled=0)
    add("character_action", guid=4, button=0, action=FADE_3, type=ACTION_SPELL)
    add("character_skills", guid=5, skill=POISONS, value=300, max=350)
    add("character_skills", guid=5, skill=SWORDS, value=350, max=350)

    items = {
        100: m1_item(100, HEARTHSTONE, 1),
        101: m1_item(101, TRAVELERS_BACKPACK, 1, bag_slots=16),
        102: m1_item(102, RANDOM_ITEM, 1, enchants={8: (94, 0, 0), 9: (98, 0, 0)}, random_property=763,
                     durability=(55, 105)),
        103: m1_item(103, BADGE_OF_JUSTICE, 1, count=30),
        104: m1_item(104, BADGE_OF_JUSTICE, 1, count=20),
        105: m1_item(105, WSG_MARK, 1, count=15),
        106: m1_item(106, WSG_MARK, 3, count=60),
        107: m1_item(107, WSG_MARK, 3, count=60),
        108: m1_item(108, PLAIN_LETTER, 1, text_id=1),
        109: m1_item(109, PLAIN_LETTER, 1, text_id=77),           # its mail is gone
        110: m1_item(110, GRIMOIRE, 0),                            # in the guild bank
        111: m1_item(111, HEARTHSTONE, 0),                         # in the guild bank
        112: m1_item(112, GRIMOIRE, 1),
        113: m0_item(113, HEARTHSTONE, 1),                         # copied from MaNGOS Zero unconverted
    }
    for guid, data in items.items():
        add("item_instance", guid=guid, owner_guid=1 if guid not in (106, 107, 110, 111) else
            (3 if guid < 110 else 0), data=data)
    for owner, bag, slot, item, entry in (
            (1, 0, 23, 100, HEARTHSTONE), (1, 0, 19, 101, TRAVELERS_BACKPACK), (1, 0, 24, 102, RANDOM_ITEM),
            (1, 101, 0, 103, BADGE_OF_JUSTICE), (1, 0, 25, 104, BADGE_OF_JUSTICE), (1, 0, 39, 105, WSG_MARK),
            (3, 0, 23, 106, WSG_MARK), (3, 0, 24, 107, WSG_MARK), (1, 0, 26, 108, PLAIN_LETTER),
            (1, 0, 27, 109, PLAIN_LETTER), (1, 0, 28, 112, GRIMOIRE), (1, 0, 29, 113, HEARTHSTONE)):
        add("character_inventory", guid=owner, bag=bag, slot=slot, item=item, item_template=entry)
    add("mail", id=1, messageType=0, sender=2, receiver=1, subject="hi", body="Dear friend", has_items=0)

    add("guild", guildid=1, name="Testers", leaderguid=1, BankMoney=1000)
    add("guild_rank", guildid=1, rid=0, rname="Guild Master", rights=0xDF1FF)
    add("guild_member", guildid=1, guid=1, rank=0)
    add("guild_bank_tab", guildid=1, TabId=0, TabName="Tab", TabIcon="")
    add("guild_bank_item", guildid=1, TabId=0, SlotId=0, item_guid=110, item_entry=GRIMOIRE)
    add("guild_bank_item", guildid=1, TabId=0, SlotId=1, item_guid=111, item_entry=HEARTHSTONE)

    add("groups", groupId=1, leaderGuid=1, isRaid=1)
    add("groups", groupId=2, leaderGuid=3, isRaid=0)
    add("group_member", groupId=1, memberGuid=1)
    add("group_member", groupId=2, memberGuid=3)
    add("pvpstats_battlegrounds", id=1, winner_team=0, bracket_id=1, type=2)
    add("pvpstats_players", battleground_id=1, character_guid=1, score_killing_blows=7)
    add("ai_playerbot_random_bots", owner=0, bot=2, time=1, validIn=1, event="add", value=1)
    add("ai_playerbot_custom_strategy", name="test", idx=1, owner=2, action_line="attack")
    add("ai_playerbot_names", name_id=900001, name="Botname", gender=0)
    conn.commit()
    conn.close()


@contextmanager
def migration(tmp_path_factory, kind: str, options: Options):
    source, target = new_name(f"src1{kind}"), new_name(f"dst2{kind}")
    report_dir = tmp_path_factory.mktemp(f"reports{kind}")
    create_db(1, source)
    try:
        build_source(source)
        config = RunConfig(
            settings=settings(), source_version=1, target_version=2, source_db=source, target_db=target,
            world_dbs={1: world_db(1), 2: world_db(2)}, repo_paths={2: os.environ["MEVO_DB_REPO_2"]},
            backup=False, report_dir=str(report_dir), options=options)
        code = run(config, UI(interactive=False, assume_yes=True))
        yield {"code": code, "source": source, "target": target, "reports": report_dir}
    finally:
        drop_db(target)
        drop_db(source)


@pytest.fixture(scope="module")
def migrated(tmp_path_factory):
    with migration(tmp_path_factory, "", Options(progress=False)) as env:
        yield env


@pytest.fixture(scope="module")
def kept(tmp_path_factory):
    with migration(tmp_path_factory, "k", Options(keep_talents=True, progress=False)) as env:
        yield env


def rows(env, sql):
    conn = connect(settings(), env["target"])
    try:
        return query(conn, sql)
    finally:
        conn.close()


def report(env):
    return json.loads(next(env["reports"].glob("*.json")).read_text(encoding="utf-8"))


def preflight(env):
    return " ".join(p["text"] for p in report(env)["preflight"])


def items(env):
    return {guid: packed.parse(data) for guid, data in rows(env, "SELECT guid, data FROM item_instance")}


def test_migration_succeeds_with_clean_checks(migrated):
    assert migrated["code"] == 0
    found = report(migrated)
    assert found["outcome"].startswith("migrated")
    assert not [p for p in found["postflight"] if p["level"] in ("error", "warning")]


def test_items_get_the_mangos_two_layout(migrated):
    data = items(migrated)
    assert {len(v) for g, v in data.items() if g != 101} == {item_data.M2_ITEM_VALUES}
    assert len(data[101]) == item_data.M2_BAG_VALUES and data[101][64] == 16       # bag size kept
    random = data[102]
    assert random[22 + 9 * 3] == 94 and random[22 + 10 * 3] == 98                   # prop slots 2-3 -> 9-10
    assert random[22 + 6 * 3:22 + 7 * 3] == [0, 0, 0]                                # prismatic slot stays empty
    assert random[59] == 763 and random[60:62] == [55, 105]                          # random property, durability


def test_items_left_in_the_vanilla_layout_are_converted_too(migrated):
    data = items(migrated)
    assert len(data[113]) == item_data.M2_ITEM_VALUES and data[113][3] == HEARTHSTONE
    assert "1 items still have the layout of an older core (1 of MaNGOS Zero), e.g. guid [113]" in preflight(migrated)


def test_badges_and_marks_move_to_the_currency_tab(migrated):
    inventory = {item: (guid, bag, slot) for guid, bag, slot, item in
                 rows(migrated, "SELECT guid, bag, slot, item FROM character_inventory")}
    data = items(migrated)
    assert inventory[105] == (1, 0, 118)                         # WSG mark (lower id) from the bank
    assert inventory[103] == (1, 0, 119)                         # Badge of Justice, both stacks merged
    assert data[103][item_data.ITEM_FIELD_STACK_COUNT] == 50
    assert 104 not in inventory and 104 not in data
    assert inventory[106] == (3, 0, 23) and inventory[107] == (3, 0, 24)   # 120 marks: above MaxCount 100
    text = preflight(migrated)
    assert "1 characters get their badges and marks of honor in the new currency tab" in text
    assert "1 extra stacks are merged into them" in text
    assert "1 characters have more of a token than MaNGOS Two allows in one stack" in text


def test_copied_letters_get_their_text(migrated):
    texts = dict(rows(migrated, "SELECT guid, text FROM item_instance WHERE guid IN (108, 109)"))
    assert texts[108] == "Dear friend" and not texts[109]
    assert items(migrated)[108][21] & 0x200                      # ITEM_DYNFLAG_READABLE
    assert "1 copied letters get the text of their mail" in preflight(migrated)
    assert "1 have no text any more" in preflight(migrated)


def test_talents_and_what_comes_with_them_are_reset(migrated):
    spells = {}
    for guid, spell in rows(migrated, "SELECT guid, spell FROM character_spell"):
        spells.setdefault(guid, set()).add(spell)
    assert spells[1] == {HEROIC_STRIKE}                           # talents, Mortal Strike rank 2, removed talent
    assert spells[2] == {HEROIC_STRIKE}                           # Mortal Strike rank 3 without the talent
    assert spells[3] == {BLESSING_OF_KINGS}                       # a normal spell in WotLK
    assert spells[4] == {FADE}                                    # merged rank becomes the rank WotLK kept
    assert rows(migrated, "SELECT action FROM character_action WHERE guid = 4") == [(FADE,)]
    assert rows(migrated, "SELECT COUNT(*) FROM character_talent") == [(0,)]
    for (at_login,) in rows(migrated, "SELECT at_login FROM characters"):
        assert at_login & 4
    dropped = report(migrated)["tables"]["character_spell"]["dropped"]
    assert dropped["talents are reset"] == 3
    assert dropped["TBC talent that is no longer a talent"] == 1
    assert dropped["comes with a talent the character no longer has (a spell it taught or a higher rank)"] == 2


def test_kept_talents_go_to_character_talent(kept):
    assert kept["code"] == 0
    assert set(rows(kept, "SELECT guid, talent_id, current_rank, spec FROM character_talent")) == {
        (1, 124, 2, 0), (1, 157, 4, 0)}                          # Improved Heroic Strike 3/3, Cruelty 5/5
    assert {s for (s,) in rows(kept, "SELECT spell FROM character_spell WHERE guid = 1")} == {HEROIC_STRIKE}
    (at_login,) = rows(kept, "SELECT at_login FROM characters WHERE guid = 1")[0]
    assert not at_login & 4
    (body,) = rows(kept, "SELECT body FROM mail WHERE receiver = 1 AND subject = 'Welcome to Wrath of the Lich King'")[0]
    assert "4 talent points did not fit and were refunded" in body       # Mortal Strike and Improved Disarm


def test_letters(migrated):
    letters = {receiver: (body, money) for receiver, body, money in rows(
        migrated, "SELECT receiver, body, money FROM mail WHERE subject = 'Welcome to Wrath of the Lich King'")}
    body, money = letters[1]
    assert "talents were reset" in body and "- Grimoire of Blood Pact (Rank 4)" in body
    assert "Spells that came with talents you no longer have" in body
    assert money == GRIMOIRE_PRICE                    # the guild bank's grimoire is refunded to the guild
    assert "Spells that came with talents you no longer have" in letters[2][0]


def test_character_columns(migrated):
    chars = {guid: rest for guid, *rest in rows(
        migrated, "SELECT guid, knownTitles, taximask, drunk, equipmentCache, map, zone FROM characters")}
    titles, taxi, drunk, cache, _, _ = chars[1]
    assert packed.parse(titles) == [4, 0, 0, 0, 0, 0]
    assert packed.parse(taxi) == [1] + [0] * 13
    assert drunk == 50
    assert packed.parse(cache)[0] == 0 and packed.parse(cache)[30] == HEARTHSTONE
    assert chars[5][4:] == [0, 1519]                              # was in Karazhan
    assert rows(migrated, "SELECT skill FROM character_skills") == [(SWORDS,)]
    assert "skill 40 (1x)" in preflight(migrated)


def test_guild_bank(migrated):
    assert rows(migrated, "SELECT item_guid, item_entry FROM guild_bank_item") == [(111, HEARTHSTONE)]
    assert rows(migrated, "SELECT BankMoney FROM guild") == [(1000 + GRIMOIRE_PRICE,)]
    assert "1 removed items were in the bank of 1 guilds" in preflight(migrated)


def test_groups_pvpstats_and_playerbots(migrated):
    assert set(rows(migrated, "SELECT groupId, groupType FROM `groups`")) == {(1, 2), (2, 0)}
    assert rows(migrated, "SELECT player_guid, score_killing_blows FROM pvpstats_players") == [(1, 7)]
    assert rows(migrated, "SELECT bot, event FROM ai_playerbot_random_bots") == [(2, "add")]
    assert rows(migrated, "SELECT COUNT(*) FROM ai_playerbot_names WHERE name = 'Botname'") == [(0,)]
    tables = report(migrated)["tables"]
    assert tables["ai_playerbot_custom_strategy"]["action"] == "skip"
    assert tables["ai_playerbot_names"]["action"] == "skip"


def test_an_outdated_source_database_is_refused(tmp_path_factory):
    source = new_name("old1")
    create_db(1, source)
    try:
        conn = connect(settings(), source)
        cur = conn.cursor()
        cur.execute(f"ALTER TABLE {q(source)}.mail DROP COLUMN body, ADD COLUMN itemTextId INT NOT NULL DEFAULT 0")
        cur.close()
        conn.close()
        report_dir = tmp_path_factory.mktemp("reportsold")
        config = RunConfig(settings=settings(), source_version=1, target_version=2, source_db=source,
                           target_db=new_name("never"), world_dbs={1: world_db(1), 2: world_db(2)},
                           backup=False, report_dir=str(report_dir), dry_run=True, options=Options(progress=False))
        assert run(config, UI(interactive=False, assume_yes=True)) != 0
        found = json.loads(next(report_dir.glob("*.json")).read_text(encoding="utf-8"))
        assert any("older than the newest MaNGOS One character database" in p["text"] and "`mail`.`body`" in p["text"]
                   for p in found["preflight"] if p["level"] == "error")
    finally:
        drop_db(source)


@pytest.mark.skipif(not os.environ.get("MEVO_DB_REPO_1"), reason="set MEVO_DB_REPO_1")
def test_m0_to_m2_in_one_run(tmp_path_factory):
    source, target = new_name("src0chain"), new_name("dst2chain")
    create_db(0, source)
    try:
        conn = connect(settings(), source)
        add = Inserter(conn, source)
        add("characters", guid=1, account=1, name="Chained", race=HUMAN, **{"class": WARRIOR}, level=60, map=0,
            exploredZones="0 " * 64, taximask="0 " * 8)
        values = [0] * item_data.M0_ITEM_VALUES
        values[0], values[2], values[3], values[6], values[14] = 1, 3, HEARTHSTONE, 1, 1
        add("item_instance", guid=1, owner_guid=1, data=packed.dump(values))
        add("character_inventory", guid=1, bag=0, slot=23, item=1, item_template=HEARTHSTONE)
        conn.commit()
        conn.close()
        config = RunConfig(
            settings=settings(), source_version=0, target_version=2, source_db=source, target_db=target,
            world_dbs={0: world_db(0), 1: world_db(1), 2: world_db(2)},
            repo_paths={1: os.environ["MEVO_DB_REPO_1"], 2: os.environ["MEVO_DB_REPO_2"]},
            backup=False, report_dir=str(tmp_path_factory.mktemp("reportschain")), options=Options(progress=False))
        assert run(config, UI(interactive=False, assume_yes=True)) == 0
        env = {"target": target}
        (data,) = rows(env, "SELECT data FROM item_instance")[0]
        assert len(packed.parse(data)) == item_data.M2_ITEM_VALUES
        assert rows(env, "SELECT name, at_login & 4 FROM characters") == [("Chained", 4)]
        conn = connect(settings())
        assert f"{target}_m1" in databases(conn)                  # the step in between stays for inspection
        conn.close()
    finally:
        drop_db(f"{target}_m1")
        drop_db(target)
        drop_db(source)
