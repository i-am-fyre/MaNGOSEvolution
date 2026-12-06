"""End to end: build a small MaNGOS Two character DB, migrate it to MaNGOS Three, check everything."""
import json
import os

import pytest

from lib.db import connect, query
from lib.engine import Options
from lib.formats import item_data, packed
from lib.runner import UI, RunConfig, run

from .helpers import Inserter, create_db, drop_db, new_name, requires_db, settings, world_db

pytestmark = [pytest.mark.integration, requires_db,
              pytest.mark.skipif(not (os.environ.get("MEVO_DB_REPO_2") and os.environ.get("MEVO_DB_REPO_3")),
                                 reason="set MEVO_DB_REPO_2 and MEVO_DB_REPO_3")]

HUMAN, WARRIOR, HUNTER = 1, 1, 3
HEARTHSTONE, TRAVELERS_BACKPACK, SHACKLE_KEY, TEST_TOKEN = 6948, 4500, 4103, 37711
NOTCHED_SHORTSWORD, COGSPINNER_GOGGLES = 727, 23758      # random property / random suffix items
EMBLEM_OF_FROST, EMBLEM_OF_TRIUMPH, BADGE_OF_JUSTICE, EMBLEM_OF_HEROISM = 49426, 47241, 29434, 40752
WSG_MARK, WINTERGRASP_MARK, CHAMPIONS_SEAL = 20558, 43589, 44990
JUSTICE, HONOR, CHAMPIONS_SEAL_CURRENCY = 395, 392, 241
MORTAL_STRIKE, MORTAL_STRIKE_2 = 12294, 21551             # a WotLK talent and a rank that needs it
IMPROVED_HEROIC_STRIKE = 124                              # talent id
HEROIC_STRIKE, HEROIC_STRIKE_2 = 78, 284                  # Cataclysm keeps rank 1 only
PET_TALENT = 19596
LOCKPICKING, SWORDS = 633, 43
TAXI = "3456106496 2 " + "0 " * 12


def m2_item(guid, entry, owner, bag_slots=0, enchants=None, random_property=0, seed=0, count=1):
    values = [0] * (item_data.M2_BAG_VALUES if bag_slots else item_data.M2_ITEM_VALUES)
    values[0], values[1], values[2], values[3], values[4] = guid, 0x40000000, 7 if bag_slots else 3, entry, 1065353216
    values[6], values[8], values[14] = owner, owner, count
    for slot, enchant in (enchants or {}).items():
        values[22 + slot * 3] = enchant
    values[58], values[59] = seed, random_property % (1 << 32)
    values[60:62] = [40, 50]
    if bag_slots:
        values[64] = bag_slots
    return packed.dump(values)


def build_source(db: str) -> None:
    conn = connect(settings(), db)
    add = Inserter(conn, db)
    for guid, name, cls, honor, arena in ((1, "Rich", WARRIOR, 75000, 5000), (2, "Modest", WARRIOR, 2000, 0),
                                          (3, "Hunter", HUNTER, 0, 0)):
        add("characters", guid=guid, account=guid, name=name, race=HUMAN, **{"class": cls}, level=80, map=0,
            position_x=-8949.95, position_y=-132.493, position_z=83.5312, zone=12, knownTitles="4 0 0 0 0 0 ",
            taximask=TAXI, exploredZones="7 " + "0 " * 127, totalHonorPoints=honor, arenaPoints=arena)
        add("character_homebind", guid=guid, map=0, zone=12, position_x=-8949.95, position_y=-132.493,
            position_z=83.5312)
    for guid, spell in ((1, MORTAL_STRIKE), (1, MORTAL_STRIKE_2), (1, HEROIC_STRIKE), (2, HEROIC_STRIKE_2)):
        add("character_spell", guid=guid, spell=spell, active=1, disabled=0)
    add("character_talent", guid=1, talent_id=IMPROVED_HEROIC_STRIKE, current_rank=2, spec=0)
    add("character_glyphs", guid=1, spec=0, slot=0, glyph=161)
    add("character_skills", guid=2, skill=LOCKPICKING, value=300, max=300)
    add("character_skills", guid=2, skill=SWORDS, value=400, max=400)
    add("character_pet", id=1, entry=299, owner=3, name="Pet", curhappiness=900000)
    add("pet_spell", guid=1, spell=PET_TALENT, active=1)

    items = {
        100: (1, 0, 23, m2_item(100, HEARTHSTONE, 1)),
        101: (1, 0, 19, m2_item(101, TRAVELERS_BACKPACK, 1, bag_slots=16)),
        102: (1, 0, 118, m2_item(102, EMBLEM_OF_FROST, 1, count=150)),
        103: (1, 0, 119, m2_item(103, EMBLEM_OF_TRIUMPH, 1, count=400)),
        104: (1, 0, 120, m2_item(104, BADGE_OF_JUSTICE, 1, count=10)),
        105: (1, 0, 121, m2_item(105, EMBLEM_OF_HEROISM, 1, count=3)),
        106: (1, 0, 122, m2_item(106, WSG_MARK, 1, count=20)),
        107: (1, 0, 123, m2_item(107, WINTERGRASP_MARK, 1, count=50)),
        108: (1, 0, 124, m2_item(108, CHAMPIONS_SEAL, 1, count=12)),
        109: (1, 0, 125, m2_item(109, TEST_TOKEN, 1)),                   # no conversion: mailed
        110: (2, 0, 86, m2_item(110, SHACKLE_KEY, 2)),                   # on the keyring: mailed
        114: (2, 0, 19, m2_item(114, TRAVELERS_BACKPACK, 2, bag_slots=16)),
        111: (2, 114, 0, m2_item(111, EMBLEM_OF_FROST, 2, count=20)),     # tokens in a bag convert too
        112: (2, 0, 24, m2_item(112, NOTCHED_SHORTSWORD, 2, enchants={9: 101, 10: 102, 11: 103}, random_property=5)),
        113: (2, 0, 25, m2_item(113, COGSPINNER_GOGGLES, 2, enchants={0: 7, 7: 201, 8: 202, 9: 203},
                                random_property=-63, seed=1234)),
    }
    for guid, (owner, bag, slot, data) in items.items():
        add("item_instance", guid=guid, owner_guid=owner, data=data)
        add("character_inventory", guid=owner, bag=bag, slot=slot, item=guid,
            item_template=packed.parse(data)[3])
    add("petition", ownerguid=1, petitionguid=500, name="Arena team", type=2)
    add("petition_sign", ownerguid=1, petitionguid=500, playerguid=2, type=2)
    add("petition", ownerguid=2, petitionguid=501, name="Guild", type=9)
    add("petition_sign", ownerguid=2, petitionguid=501, playerguid=1, type=9)
    add("pvpstats_battlegrounds", id=1, winner_team=0, bracket_id=1, type=2)
    add("pvpstats_players", battleground_id=1, player_guid=1, score_killing_blows=7)
    conn.commit()
    conn.close()


@pytest.fixture(scope="module")
def migrated(tmp_path_factory):
    source, target = new_name("src2"), new_name("dst3")
    report_dir = tmp_path_factory.mktemp("reports")
    create_db(2, source)
    try:
        build_source(source)
        config = RunConfig(
            settings=settings(), source_version=2, target_version=3, source_db=source, target_db=target,
            world_dbs={2: world_db(2), 3: world_db(3)}, repo_paths={3: os.environ["MEVO_DB_REPO_3"]},
            backup=False, report_dir=str(report_dir), options=Options(progress=False, keep_talents=True))
        code = run(config, UI(interactive=False, assume_yes=True))
        yield {"code": code, "target": target, "reports": report_dir}
    finally:
        drop_db(target)
        drop_db(source)


def rows(env, sql):
    conn = connect(settings(), env["target"])
    try:
        return query(conn, sql)
    finally:
        conn.close()


def report(env):
    return json.loads(next(env["reports"].glob("*.json")).read_text(encoding="utf-8"))


def items(env):
    return {guid: packed.parse(data) for guid, data in rows(env, "SELECT guid, data FROM item_instance")}


def test_migration_succeeds_with_clean_checks(migrated):
    assert migrated["code"] == 0
    found = report(migrated)
    assert found["outcome"].startswith("migrated")
    assert not [p for p in found["postflight"] if p["level"] in ("error", "warning")]
    # --keep-talents is not offered for Cataclysm
    assert any("--keep-talents is not available" in p["text"] for p in found["preflight"])


def test_items_get_the_mangos_three_layout(migrated):
    data = items(migrated)
    assert {len(v) for g, v in data.items() if g not in (101, 114)} == {item_data.M3_ITEM_VALUES}
    assert len(data[101]) == item_data.M3_BAG_VALUES and data[101][74] == 16
    hearthstone = data[100]
    assert hearthstone[:8] == [100, 0x40000000, 0, 0, 3, HEARTHSTONE, 1065353216, 0]    # OBJECT_FIELD_DATA added
    assert hearthstone[8] == 1 and hearthstone[16] == 1 and hearthstone[71:73] == [40, 50]
    bear = data[112]                                     # "of the Bear": M3 puts the stats in slots 11-13
    assert [bear[24 + slot * 3] for slot in (11, 12, 13)] == [101, 102, 103] and bear[70] == 5
    suffix = data[113]                                   # random suffix: slots 10-12, seed and id kept
    assert suffix[24] == 7 and [suffix[24 + slot * 3] for slot in (10, 11, 12)] == [201, 202, 203]
    assert suffix[69] == 1234 and item_data.signed(suffix[70]) == -63


def test_tokens_and_points_become_currencies_as_on_retail(migrated):
    found = {(g, c): n for g, c, n in rows(migrated, "SELECT guid, id, totalCount FROM character_currencies")}
    # Rich: 550 emblems * 11.58 = 6,369 Justice Points; honor 75,000 * 0.024 + arena 5,000 * 0.85 + 20 marks
    # * 2.976 + 50 Wintergrasp marks * 19.08 = 7,063.52 Honor Points: both capped at 4,000 (stored in hundredths)
    assert found[(1, JUSTICE)] == 400000 and found[(1, HONOR)] == 400000
    assert found[(1, CHAMPIONS_SEAL_CURRENCY)] == 12
    # Modest: 20 emblems (in a bag) = 231.6 Justice Points; 2,000 old honor = 48 Honor Points
    assert found[(2, JUSTICE)] == 23160 and found[(2, HONOR)] == 4800
    assert (3, HONOR) not in found
    left = {i for (i,) in rows(migrated, "SELECT item FROM character_inventory")}
    assert not left & {102, 103, 104, 105, 106, 107, 108, 111}           # converted tokens are gone


def test_letters_bring_the_gold_and_explain(migrated):
    letters = {r: (money, body) for r, money, body in rows(
        migrated, "SELECT receiver, money, body FROM mail WHERE subject = 'Welcome to Cataclysm'")}
    money, body = letters[1]
    # badges and emblems: 10 * 1g83s30c + 3 * 5g50s; above the cap: 2,369 Justice Points * 47s50c and
    # 3,063.52 Honor Points * 35s
    assert money == 10 * 18330 + 3 * 55000 + 236900 * 4750 // 100 + 306352 * 35
    assert "4,000 Justice Points" in body and "talents were reset" in body and "glyphs were removed" in body
    assert "231 Justice Points" in letters[2][1]


def test_keys_and_leftover_tokens_are_mailed(migrated):
    assert rows(migrated, "SELECT COUNT(*) FROM character_inventory WHERE bag = 0 AND slot >= 86")[0][0] == 0
    mailed = {(item, receiver) for item, receiver in rows(
        migrated, "SELECT mi.item_guid, m.receiver FROM mail_items mi JOIN mail m ON m.id = mi.mail_id "
                  "WHERE m.subject = 'Your keys and tokens'")}
    assert mailed == {(109, 1), (110, 2)}
    key = items(migrated)[110]
    assert key[8] == 2 and key[10:12] == [0, 0]                           # owner kept, container cleared


def test_talents_glyphs_and_pet_talents_are_reset(migrated):
    assert rows(migrated, "SELECT COUNT(*) FROM character_talent")[0][0] == 0
    assert rows(migrated, "SELECT COUNT(*) FROM character_glyphs")[0][0] == 0
    spells = {(g, s) for g, s in rows(migrated, "SELECT guid, spell FROM character_spell")}
    assert (1, MORTAL_STRIKE) not in spells and (1, MORTAL_STRIKE_2) not in spells
    assert (1, HEROIC_STRIKE) in spells and (2, HEROIC_STRIKE) in spells       # rank 2 became rank 1
    assert rows(migrated, "SELECT COUNT(*) FROM pet_spell")[0][0] == 0
    assert all(at_login & 0x04 for (at_login,) in rows(migrated, "SELECT at_login FROM characters"))


def test_character_columns_get_the_cataclysm_format(migrated):
    taxi, titles, zones = rows(migrated, "SELECT taximask, knownTitles, exploredZones FROM characters "
                                         "WHERE guid = 1")[0]
    assert packed.parse(taxi)[:5] == [0, 0, 0, 206, 2] and len(packed.parse(taxi)) == 114
    assert packed.parse(titles) == [4] + [0] * 7
    assert packed.parse(zones)[0] == 7 and len(packed.parse(zones)) == 156


def test_other_tables(migrated):
    assert {s for (s,) in rows(migrated, "SELECT skill FROM character_skills")} == {SWORDS}
    assert rows(migrated, "SELECT petitionguid FROM petition") == [(501,)]
    assert rows(migrated, "SELECT petitionguid FROM petition_sign") == [(501,)]
    assert rows(migrated, "SELECT character_guid, score_killing_blows FROM pvpstats_players") == [(1, 7)]
