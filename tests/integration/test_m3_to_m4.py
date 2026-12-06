"""End to end: build a small MaNGOS Three character DB, migrate it to MaNGOS Four, check everything."""
import json
import os

import pytest

from lib.db import connect, query
from lib.engine import Options
from lib.formats import item_data, packed
from lib.runner import UI, RunConfig, run

from .helpers import Inserter, create_db, drop_db, new_name, requires_db, settings, world_db

pytestmark = [pytest.mark.integration, requires_db,
              pytest.mark.skipif(not (os.environ.get("MEVO_DB_REPO_3") and os.environ.get("MEVO_DB_REPO_4")),
                                 reason="set MEVO_DB_REPO_3 and MEVO_DB_REPO_4")]

HUMAN, NIGHT_ELF, WARRIOR, HUNTER, DRUID = 1, 4, 1, 3, 11
HEARTHSTONE, TRAVELERS_BACKPACK, NOTCHED_SHORTSWORD = 6948, 4500, 727
JUSTICE, HONOR, VALOR, CONQUEST, CHAMPIONS_SEAL, EPICUREAN, CHEFS_AWARD = 395, 392, 396, 390, 241, 81, 402
MORTAL_STRIKE = 12294                     # Arms' primary spell in Cataclysm: kept, MaNGOS Four cannot give it back
FERAL_CHARGE_BEAR = 16979                 # taught by the Feral Charge talent (49377)
PET_TALENT = 19596
ARMS = 746


def m3_item(guid, entry, owner, bag_slots=0, enchants=None, random_property=0):
    values = [0] * (item_data.M3_BAG_VALUES if bag_slots else item_data.M3_ITEM_VALUES)
    values[0], values[1], values[4], values[5], values[6] = guid, 0x40000000, 7 if bag_slots else 3, entry, 1065353216
    values[8], values[10], values[16] = owner, owner, 1
    for slot, enchant in (enchants or {}).items():
        values[24 + slot * 3] = enchant
    values[70] = random_property
    values[71:73] = [40, 50]
    if bag_slots:
        values[74] = bag_slots
    return packed.dump(values)


def build_source(db: str) -> None:
    conn = connect(settings(), db)
    add = Inserter(conn, db)
    for guid, name, race, cls, trees in ((1, "Arms", HUMAN, WARRIOR, f"{ARMS} 0 "), (2, "Bear", NIGHT_ELF, DRUID, "0 0 "),
                                         (3, "Hunter", HUMAN, HUNTER, "0 0 ")):
        add("characters", guid=guid, account=guid, name=name, race=race, **{"class": cls}, level=85, map=0,
            position_x=-8949.95, position_y=-132.493, position_z=83.5312, zone=12, knownTitles="4 " + "0 " * 7,
            taximask="1 2 " + "0 " * 112, exploredZones="7 " + "0 " * 155, primary_trees=trees)
        add("character_homebind", guid=guid, map=0, zone=12, position_x=-8949.95, position_y=-132.493,
            position_z=83.5312)
    add("character_spell", guid=1, spell=MORTAL_STRIKE, active=1, disabled=0)
    add("character_spell", guid=2, spell=FERAL_CHARGE_BEAR, active=1, disabled=0)
    add("character_talent", guid=1, talent_id=8176, current_rank=2, spec=0)
    add("character_glyphs", guid=1, spec=0, slot=0, glyph=161)
    add("character_pet", id=1, entry=299, owner=3, name="Pet")
    add("pet_spell", guid=1, spell=PET_TALENT, active=1)
    for guid, currency, amount in ((1, VALOR, 150000), (1, JUSTICE, 300000), (1, CHAMPIONS_SEAL, 5),
                                   (1, CHEFS_AWARD, 5), (2, CONQUEST, 50000)):
        add("character_currencies", guid=guid, id=currency, totalCount=amount)
    items = {
        100: (1, 0, 23, m3_item(100, HEARTHSTONE, 1)),
        101: (1, 0, 19, m3_item(101, TRAVELERS_BACKPACK, 1, bag_slots=16)),
        102: (1, 101, 0, m3_item(102, NOTCHED_SHORTSWORD, 1, enchants={11: 101, 12: 102, 13: 103},
                                 random_property=5)),
    }
    for guid, (owner, bag, slot, data) in items.items():
        add("item_instance", guid=guid, owner_guid=owner, data=data)
        add("character_inventory", guid=owner, bag=bag, slot=slot, item=guid, item_template=packed.parse(data)[5])
    add("groups", groupId=1, leaderGuid=1, groupType=0)
    add("group_member", groupId=1, memberGuid=1, roles=2)
    conn.commit()
    conn.close()


@pytest.fixture(scope="module")
def migrated(tmp_path_factory):
    source, target = new_name("src3"), new_name("dst4")
    report_dir = tmp_path_factory.mktemp("reports")
    create_db(3, source)
    try:
        build_source(source)
        config = RunConfig(
            settings=settings(), source_version=3, target_version=4, source_db=source, target_db=target,
            world_dbs={3: world_db(3), 4: world_db(4)}, repo_paths={4: os.environ["MEVO_DB_REPO_4"]},
            backup=False, report_dir=str(report_dir), options=Options(progress=False))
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


def test_migration_succeeds_and_warns_about_mangos_four(migrated):
    assert migrated["code"] == 0
    found = report(migrated)
    assert found["outcome"].startswith("migrated")
    assert not [p for p in found["postflight"] if p["level"] in ("error", "warning")]
    assert any(p["level"] == "warning" and "early stage" in p["text"] for p in found["preflight"])


def test_items_get_the_mangos_four_layout(migrated):
    data = items(migrated)
    hearthstone, bag, sword = data[100], data[101], data[102]
    assert len(hearthstone) == item_data.M4_ITEM_VALUES and len(sword) == item_data.M4_ITEM_VALUES
    assert hearthstone[:8] == [100, 0x40000000, 0, 0, 3, HEARTHSTONE, 0, 1065353216]   # DYNAMICFLAGS added
    assert hearthstone[8] == 1 and hearthstone[16] == 1 and hearthstone[65:67] == [40, 50]
    assert len(bag) == item_data.M4_BAG_VALUES and bag[141] == 16                       # slot count after the slots
    # slots 11 and 12 fit; slot 13 would overwrite the random property id and durability
    assert [sword[24 + slot * 3] for slot in (11, 12)] == [101, 102] and sword[64] == 5 and sword[65:67] == [40, 50]


def test_currencies_change_as_on_retail(migrated):
    found = {(g, c): n for g, c, n in rows(migrated, "SELECT guid, id, totalCount FROM character_currencies")}
    assert found == {(1, JUSTICE): 400000, (1, CHAMPIONS_SEAL): 5, (1, EPICUREAN): 5, (2, HONOR): 50000}
    letters = {r: (money, body) for r, money, body in rows(
        migrated, "SELECT receiver, money, body FROM mail WHERE subject = 'Welcome to Mists of Pandaria'")}
    assert letters[1][0] == 50000 * 4700 // 100                          # 500 Justice Points above the cap * 47s
    assert "4,000 Justice Points" in letters[1][1] and "500 Honor Points" in letters[2][1]


def test_talents_are_left_out(migrated):
    assert rows(migrated, "SELECT COUNT(*) FROM character_talent")[0][0] == 0
    assert rows(migrated, "SELECT COUNT(*) FROM character_glyphs")[0][0] == 0
    assert rows(migrated, "SELECT COUNT(*) FROM pet_spell")[0][0] == 0
    spells = {(g, s) for g, s in rows(migrated, "SELECT guid, spell FROM character_spell")}
    assert (1, MORTAL_STRIKE) in spells and (2, FERAL_CHARGE_BEAR) not in spells
    assert rows(migrated, "SELECT primary_trees FROM characters WHERE guid = 1") == [("0 0 ",)]
    body = rows(migrated, "SELECT body FROM mail WHERE receiver = 1")[0][0]
    assert "cannot offer the new talents yet" in body


def test_character_columns_get_the_mop_size(migrated):
    taxi, zones = rows(migrated, "SELECT taximask, exploredZones FROM characters WHERE guid = 1")[0]
    assert packed.parse(taxi)[:3] == [1, 2, 0] and len(packed.parse(taxi)) == 162
    assert packed.parse(zones)[0] == 7 and len(packed.parse(zones)) == 200
    assert rows(migrated, "SELECT groupId, memberGuid FROM group_member") == [(1, 1)]
