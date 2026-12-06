"""End to end: build a small MaNGOS Zero character DB, migrate it to MaNGOS One, check everything."""
import json
import os
from contextlib import contextmanager

import pytest

from lib.db import connect, q, query
from lib.engine import Options
from lib.formats import item_data, packed
from lib.runner import UI, RunConfig, run

from .helpers import Inserter, create_db, drop_db, new_name, requires_db, settings, world_db

pytestmark = [pytest.mark.integration, requires_db]

HUMAN, ORC, TAUREN = 1, 2, 6
WARRIOR, HUNTER, ROGUE, WARLOCK, DRUID = 1, 3, 4, 9, 11
HEARTHSTONE, SMALL_POUCH, RANDOM_ITEM, TEMP_ITEM = 6948, 2102, 9800, 11684
GONE_ITEM, GONE_BAG, GONE_AUCTION_ITEM = 999999, 999998, 999997
DENTED_BUCKLER_M0, DENTED_BUCKLER_M1 = 1166, 17183         # renumbered by Blizzard in 2.0
OVERSEERS_RING, OVERSEERS_RING_PRICE = 1189, 625           # in mangos0, not in mangos1; the TBC client knows it
TRAVELERS_BACKPACK, SCARLET_KEY = 4500, 7146
FEL_STEED_SADDLEBAGS = 932           # a unique bag; cannot stack in either core
SHREDDER_MANUAL_PAGE = 16645         # stacks to 10 in vanilla, does not stack in TBC
SCORPID_STING_1, SCORPID_STING_2 = 3043, 14275             # TBC merged the ranks into rank 1
DETECT_INVISIBILITY, HEROIC_STRIKE, BITE = 2970, 78, 17253  # gone in TBC; still there; still there
ACTION_SPELL, ACTION_ITEM = 0x00, 0x80
# 30 points in Marksmanship (see tests/unit/test_player_data.py); TBC keeps 15 of them
MARKSMAN_1_12 = {19415, 19431, 19434, 19454, 19461, 19490, 19494, 19500, 19503, 19511}
MARKSMAN_KEPT = {19415, 19431, 19434, 19454, 19500}
IMPROVED_SCORPID_STING = 19494                              # not a TBC talent
EXPLORED = " ".join(str(i * 3) for i in range(64)) + " "


def m0_item(guid, entry, owner, bag=False, enchants=None, random_property=0, count=1):
    values = [0] * (item_data.M0_BAG_VALUES if bag else item_data.M0_ITEM_VALUES)
    values[0], values[1], values[2], values[3], values[4] = guid, 0x40000000, 7 if bag else 3, entry, 1065353216
    values[6], values[8], values[14] = owner, owner, count
    for slot, (ench_id, duration, charges) in (enchants or {}).items():
        values[22 + slot * 3:25 + slot * 3] = [ench_id, duration, charges]
    values[44] = random_property
    if bag:
        values[48] = 6
    return packed.dump(values)


def build_source(db: str, quest: int) -> None:
    conn = connect(settings(), db)
    add = Inserter(conn, db)
    homes = {1: (0, 12, -8949.95, -132.493, 83.5312), 2: (1, 14, 1629.36, -4373.39, 31.2564),
             3: (1, 215, -2917.58, -257.98, 52.9968), 4: (0, 1519, -8913.23, 554.633, 93.7944)}
    add("characters", guid=1, account=1, name="Grandmarshal", race=HUMAN, **{"class": WARRIOR}, level=60, map=0,
        position_x=-8949.95, position_y=-132.493, position_z=83.5312, zone=12, honor_highest_rank=18,
        stored_honorable_kills=100, exploredZones=EXPLORED, taximask="3456 0 0 0 0 0 0 0 ")
    add("characters", guid=2, account=2, name="Raider", race=ORC, **{"class": WARLOCK}, level=60, map=409,
        position_x=1000, position_y=-1000, position_z=-100, zone=2717, honor_highest_rank=8,
        exploredZones=EXPLORED, taximask="1 0 0 0 0 0 0 0 ")
    add("characters", guid=3, account=3, name="Zeppelin", race=TAUREN, **{"class": DRUID}, level=40, map=1,
        transguid=12345, trans_x=1.5, exploredZones=EXPLORED, taximask="0 0 0 0 0 0 0 0 ")
    add("characters", guid=4, account=4, name="Flyer", race=HUMAN, **{"class": ROGUE}, level=30, map=0,
        taxi_path="0 1 2 ", exploredZones=EXPLORED, taximask="0 0 0 0 0 0 0 0 ")
    add("characters", guid=5, account=5, name="Twink", race=TAUREN, **{"class": HUNTER}, level=39, map=1,
        exploredZones=EXPLORED, taximask="0 0 0 0 0 0 0 0 ")
    for guid, (m, zone, x, y, z) in homes.items():
        add("character_homebind", guid=guid, map=m, zone=zone, position_x=x, position_y=y, position_z=z)

    for victim_type, kind in ((4, 1), (4, 1), (3, 1), (0, 1), (3, 2)):
        add("character_honor_cp", guid=2, victim_type=victim_type, victim=1, honor=10, date=1, type=kind)

    add("character_spell", guid=1, spell=12678, active=1, disabled=0)   # Stance Mastery (vanilla only)
    add("character_spell", guid=1, spell=12294, active=1, disabled=0)   # Mortal Strike (still a talent)
    add("character_spell", guid=1, spell=SCORPID_STING_2, active=1, disabled=0)
    add("character_spell", guid=1, spell=DETECT_INVISIBILITY, active=1, disabled=0)
    add("character_spell", guid=2, spell=17806, active=1, disabled=0)   # vanilla-only warlock talent
    add("character_spell", guid=2, spell=17778, active=1, disabled=0)   # talent in both
    add("character_spell", guid=2, spell=686, active=1, disabled=0)     # Shadow Bolt
    for spell in MARKSMAN_1_12:
        add("character_spell", guid=5, spell=spell, active=1, disabled=0)

    for button, (action, kind) in enumerate(((SCORPID_STING_2, ACTION_SPELL), (DETECT_INVISIBILITY, ACTION_SPELL),
                                             (HEROIC_STRIKE, ACTION_SPELL), (HEARTHSTONE, ACTION_ITEM),
                                             (DENTED_BUCKLER_M0, ACTION_ITEM), (GONE_ITEM, ACTION_ITEM))):
        add("character_action", guid=1, button=button, action=action, type=kind)
    add("pet_spell", guid=1, spell=DETECT_INVISIBILITY, active=1)
    add("pet_spell", guid=1, spell=BITE, active=1)

    items = {
        100: m0_item(100, HEARTHSTONE, 1),
        101: m0_item(101, SMALL_POUCH, 1, bag=True),
        102: m0_item(102, RANDOM_ITEM, 1, enchants={3: (94, 0, 0), 4: (98, 0, 0)}, random_property=763),
        103: m0_item(103, TEMP_ITEM, 1, enchants={1: (525, 1222, 0)}),
        104: m0_item(104, GONE_ITEM, 1),
        105: m0_item(105, GONE_BAG, 1, bag=True),
        106: m0_item(106, HEARTHSTONE, 1),
        107: m0_item(107, GONE_ITEM, 0),
        108: m0_item(108, HEARTHSTONE, 0),
        109: m0_item(109, GONE_AUCTION_ITEM, 0),
        110: m0_item(110, HEARTHSTONE, 0),
        111: "1 2 3 ",                                                     # corrupt
        112: m0_item(112, DENTED_BUCKLER_M0, 1),
        113: m0_item(113, TRAVELERS_BACKPACK, 1, bag=True),             # first bank bag slot
        114: m0_item(114, HEARTHSTONE, 1),                               # inside that bank bag
        115: m0_item(115, SCARLET_KEY, 1),                               # first keyring slot
        116: m0_item(116, OVERSEERS_RING, 1),
        117: m0_item(117, FEL_STEED_SADDLEBAGS, 1, bag=True, count=2),  # corrupt count, as M0 playerbots leave
        118: m0_item(118, SHREDDER_MANUAL_PAGE, 1, count=5),
        119: m0_item(119, OVERSEERS_RING, 0),                            # in the mail
    }
    for guid, data in items.items():
        add("item_instance", guid=guid, owner_guid=1, data=data)
    for bag, slot, item, entry in ((0, 23, 100, HEARTHSTONE), (0, 19, 101, SMALL_POUCH), (101, 0, 102, RANDOM_ITEM),
                                   (0, 15, 103, TEMP_ITEM), (0, 24, 104, GONE_ITEM), (0, 20, 105, GONE_BAG),
                                   (105, 0, 106, HEARTHSTONE), (0, 25, 111, HEARTHSTONE),
                                   (0, 16, 112, DENTED_BUCKLER_M0), (0, 63, 113, TRAVELERS_BACKPACK),
                                   (113, 0, 114, HEARTHSTONE), (0, 81, 115, SCARLET_KEY),
                                   (0, 26, 116, OVERSEERS_RING), (0, 21, 117, FEL_STEED_SADDLEBAGS),
                                   (0, 27, 118, SHREDDER_MANUAL_PAGE)):
        add("character_inventory", guid=1, bag=bag, slot=slot, item=item, item_template=entry)

    add("mail", id=1, messageType=0, sender=2, receiver=1, subject="gone", body="", has_items=1)
    add("mail", id=2, messageType=0, sender=1, receiver=2, subject="kept", body="hello", has_items=1)
    add("mail_items", mail_id=1, item_guid=107, item_template=GONE_ITEM, receiver=1)
    add("mail_items", mail_id=1, item_guid=119, item_template=OVERSEERS_RING, receiver=1)
    add("mail_items", mail_id=2, item_guid=108, item_template=HEARTHSTONE, receiver=2)
    add("auction", id=1, houseid=2, itemguid=109, item_template=GONE_AUCTION_ITEM, itemowner=1, buyguid=3,
        lastbid=5000, startbid=100)
    add("auction", id=2, houseid=2, itemguid=110, item_template=HEARTHSTONE, itemowner=1)
    # rows pointing at items 150-154 and mail 3, which do not exist; mail 3 is the id the
    # migration's first new mail gets
    add("character_inventory", guid=1, bag=0, slot=28, item=150, item_template=HEARTHSTONE)
    add("mail_items", mail_id=3, item_guid=151, item_template=HEARTHSTONE, receiver=4)
    add("mail_items", mail_id=2, item_guid=152, item_template=HEARTHSTONE, receiver=2)
    add("auction", id=3, houseid=2, itemguid=153, item_template=HEARTHSTONE, itemowner=1, buyguid=4,
        lastbid=700, startbid=100)
    add("character_gifts", guid=1, item_guid=154, entry=HEARTHSTONE)

    add("guild", guildid=1, name="Testers", leaderguid=1)
    add("guild_rank", guildid=1, rid=0, rname="Guild Master", rights=0xFF1FF)
    add("guild_rank", guildid=1, rid=1, rname="Officer", rights=0xFF1FF)
    add("guild_rank", guildid=1, rid=2, rname="Member", rights=0x43)
    add("guild_member", guildid=1, guid=1, rank=0)
    add("guild_member", guildid=1, guid=2, rank=1)
    add("petition", ownerguid=3, petitionguid=200, name="Charter")
    add("petition_sign", ownerguid=3, petitionguid=200, playerguid=4)

    add("ai_playerbot_names", name_id=900001, name="Shortname", gender=0)        # the setup seeds lower ids
    add("ai_playerbot_names", name_id=900002, name="Thirteenchars", gender=0)
    add("character_queststatus", guid=1, quest=quest, status=1)
    add("character_queststatus", guid=1, quest=999999, status=1)
    add("creature_respawn", guid=5, respawntime=1, instance=0)
    add("character_instance", guid=2, instance=5, permanent=1)
    add("character_aura", guid=1, caster_guid=1, spell=2457)
    add("corpse", guid=1, player=2, map=409, instance=5)
    add("corpse", guid=2, player=4, map=0, instance=0)
    # older databases still have the copy an old MaNGOS Zero update left behind
    cur = conn.cursor()
    cur.execute(f"CREATE TABLE {q(db)}.item_instance_old LIKE {q(db)}.item_instance")
    cur.execute(f"INSERT INTO {q(db)}.item_instance_old (guid, owner_guid, data) VALUES (%s, %s, %s)",
                (100, 1, items[100]))
    cur.close()
    conn.commit()
    conn.close()


@contextmanager
def migration(tmp_path_factory, kind: str, options: Options, world_1: str = ""):
    source, target = new_name(f"src0{kind}"), new_name(f"dst1{kind}")
    report_dir = tmp_path_factory.mktemp(f"reports{kind}")
    create_db(0, source)
    try:
        conn = connect(settings())
        quest = query(conn, f"SELECT MIN(entry) FROM {q(world_db(1))}.quest_template")[0][0]
        conn.close()
        build_source(source, quest)
        config = RunConfig(
            settings=settings(), source_version=0, target_version=1, source_db=source, target_db=target,
            world_dbs={0: world_db(0), 1: world_1 or world_db(1)},
            repo_paths={1: os.environ["MEVO_DB_REPO_1"]} if os.environ.get("MEVO_DB_REPO_1") else {},
            backup=False, report_dir=str(report_dir), options=options)
        code = run(config, UI(interactive=False, assume_yes=True))
        yield {"code": code, "source": source, "target": target, "reports": report_dir, "quest": quest,
               "config": config}
    finally:
        drop_db(target)
        drop_db(source)


@pytest.fixture(scope="module")
def migrated(tmp_path_factory):
    with migration(tmp_path_factory, "", Options(allow_broken_items=True, progress=False)) as env:
        yield env


@pytest.fixture(scope="module")
def kept(tmp_path_factory):
    """--keep-talents --keep-removed-items, against a scratch copy of the world tables it reads and writes."""
    world = new_name("world1")
    conn = connect(settings())
    cur = conn.cursor()
    try:
        cur.execute(f"CREATE DATABASE {q(world)}")
        for table in ("item_template", "quest_template"):
            cur.execute(f"CREATE TABLE {q(world)}.{q(table)} LIKE {q(world_db(1))}.{q(table)}")
            cur.execute(f"INSERT INTO {q(world)}.{q(table)} SELECT * FROM {q(world_db(1))}.{q(table)}")
        conn.commit()
    finally:
        cur.close()
        conn.close()
    try:
        options = Options(allow_broken_items=True, keep_talents=True, keep_removed_items=True, progress=False)
        with migration(tmp_path_factory, "k", options, world_1=world) as env:
            env["world"] = world
            yield env
    finally:
        drop_db(world)


def rows(env, sql):
    conn = connect(settings(), env["target"])
    try:
        return query(conn, sql)
    finally:
        conn.close()


def test_migration_succeeds_with_clean_checks(migrated):
    assert migrated["code"] == 0
    report = json.loads(next(migrated["reports"].glob("*.json")).read_text(encoding="utf-8"))
    assert report["outcome"].startswith("migrated")
    assert not [p for p in report["postflight"] if p["level"] == "error"]


def test_pvp_ranks_become_titles_and_lifetime_kills(migrated):
    chars = {g: (titles, kills, chosen) for g, titles, kills, chosen in
             rows(migrated, "SELECT guid, knownTitles, totalKills, chosenTitle FROM characters")}
    assert chars[1] == (f"{0x7FFE} 0 ", 100, 0)                       # Private .. Grand Marshal
    horde_rank_4 = sum(1 << t for t in range(15, 19))                  # Scout .. Senior Sergeant
    assert chars[2] == (f"{horde_rank_4} 0 ", 3, 0)                    # 3 honorable kills in honor_cp
    assert chars[3][0] == "0 0 "


def test_packed_character_columns_get_the_mangos_one_lengths(migrated):
    for explored, taxi, at_login in rows(migrated, "SELECT exploredZones, taximask, at_login FROM characters"):
        assert packed.parse(explored)[:64] == packed.parse(EXPLORED)
        assert len(packed.parse(explored)) == 128
        assert len(packed.parse(taxi)) == 16
        assert at_login & 4


def test_characters_outside_the_open_world_are_sent_home(migrated):
    where = {g: (m, zone, trans, path or "") for g, m, zone, trans, path in
             rows(migrated, "SELECT guid, map, zone, transguid, taxi_path FROM characters")}
    assert where[1] == (0, 12, 0, "")                # untouched
    assert where[2][:2] == (1, 14)                   # Molten Core -> Orgrimmar hearth
    assert where[3][:3] == (1, 215, 0)               # off the zeppelin
    assert where[4] == (0, 1519, 0, "")              # off the flight path


def test_items_are_converted_and_unknown_ones_removed(migrated):
    data = dict(rows(migrated, "SELECT guid, data FROM item_instance"))
    assert sorted(data) == [100, 101, 102, 103, 106, 108, 110, 112, 113, 114, 115, 117, 118]
    for guid, text in data.items():
        assert len(packed.parse(text)) == (134 if guid in (101, 113, 117) else 60)
    random_item = packed.parse(data[102])
    assert random_item[22 + 8 * 3] == 94 and random_item[22 + 9 * 3] == 98 and random_item[56] == 763
    assert packed.parse(data[103])[25:27] == [525, 1222]
    inventory = dict(rows(migrated, "SELECT item, item_template FROM character_inventory"))
    assert set(inventory) == {100, 101, 102, 103, 106, 112, 113, 114, 115, 117, 118}   # 106: in the removed bag
    assert packed.parse(data[112])[3] == inventory[112] == DENTED_BUCKLER_M1
    where = {item: (bag, slot) for item, bag, slot in rows(migrated, "SELECT item, bag, slot FROM character_inventory")}
    assert where[113] == (0, 67)              # first bank bag slot of TBC
    assert where[114] == (113, 0)             # still inside it
    assert where[115] == (0, 86)              # first keyring slot of TBC
    assert where[103] == (0, 15)              # equipment untouched


def report(env):
    return json.loads(next(env["reports"].glob("*.json")).read_text(encoding="utf-8"))


def test_stack_counts_mangos_one_would_refuse(migrated):
    data = dict(rows(migrated, "SELECT guid, data FROM item_instance"))
    assert packed.parse(data[117])[item_data.ITEM_FIELD_STACK_COUNT] == 1     # MaNGOS One would mail the bag
    assert packed.parse(data[118])[item_data.ITEM_FIELD_STACK_COUNT] == 5     # valid in vanilla: MaNGOS One splits it
    found = report(migrated)
    preflight = " ".join(p["text"] for p in found["preflight"])
    assert "1 items that cannot stack have a stack count above 1, e.g. Fel Steed Saddlebags [932] (1x)" in preflight
    assert ("1 items are stacked higher than MaNGOS One allows (Shredder Operating Manual - Page 1 up to 5, "
            "MaNGOS One allows 1)") in preflight
    assert found["tables"]["item_instance"]["notes"]["stack count of an item that cannot stack set to 1"] == 1
    leftover = found["tables"]["item_instance_old"]
    assert (leftover["action"], leftover["read"], leftover["written"]) == ("skip", 1, 0)
    assert leftover["reason"].startswith("not used by MaNGOS Zero")


def test_mail_and_auctions_of_removed_items(migrated):
    mails = {i: (receiver, has_items, money, kind) for i, receiver, has_items, money, kind in
             rows(migrated, "SELECT id, receiver, has_items, money, messageType FROM mail")}
    assert mails[1][1] == 0                          # its only item was removed
    assert mails[2][1] == 1
    refunds = sorted(m[:3] for m in mails.values() if m[3] == 2)
    assert refunds == [(3, 0, 5000), (4, 0, 700)]    # bids on the cancelled and the item-less auction come back
    assert rows(migrated, "SELECT mail_id, item_guid FROM mail_items") == [(2, 108)]
    assert rows(migrated, "SELECT id FROM auction") == [(2,)]


def test_rows_already_pointing_at_nothing_are_left_out(migrated):
    found = report(migrated)
    dropped = {table: found["tables"][table]["dropped"]
               for table in ("character_inventory", "mail_items", "auction", "character_gifts")}
    already = "already missing in the source database"
    assert dropped["character_inventory"][f"the item does not exist ({already})"] == 1
    assert dropped["mail_items"][f"neither the mail nor the item exists ({already})"] == 1
    assert dropped["mail_items"][f"the item does not exist ({already})"] == 1
    assert dropped["character_gifts"][f"the wrapped item does not exist ({already})"] == 1
    assert [n for reason, n in dropped["auction"].items()
            if reason.startswith("auction of an item that does not exist") and reason.endswith("mailed back")] == [1]
    assert rows(migrated, "SELECT COUNT(*) FROM character_gifts") == [(0,)]
    # no mail, the migration's own included, shows another mail's items
    assert rows(migrated, "SELECT COUNT(*) FROM mail_items i JOIN mail m ON m.id = i.mail_id "
                          "WHERE m.receiver <> i.receiver OR m.has_items = 0") == [(0,)]
    preflight = " ".join(p["text"] for p in found["preflight"])
    assert "5 rows point at items or mail that do not exist, already in the source database" in preflight
    assert not [p for p in found["postflight"] if "already in the source" in p["text"]]


def letters(env):
    """The migration's letters: normal mail from nobody (as the server's .send mail command sends it)."""
    return {receiver: (subject, body, money, stationery, (expire - deliver) // 86400)
            for receiver, subject, body, money, stationery, expire, deliver in rows(
                env, "SELECT receiver, subject, body, money, stationery, expire_time, deliver_time FROM mail "
                     "WHERE messageType = 0 AND sender = 0")}


def test_letters_explain_the_talent_reset_and_refund_removed_items(migrated):
    sent = letters(migrated)
    assert set(sent) == {1, 2, 5}                    # 3 and 4 had no talents and lost no items
    subject, body, money, stationery, days = sent[1]
    assert (subject, stationery, days) == ("Welcome to The Burning Crusade", 61, 90)
    assert "talents were reset" in body
    assert "- Overseer's Ring x2" in body                                      # in the backpack and in the mail
    assert "sell price is attached" in body
    assert money == 2 * OVERSEERS_RING_PRICE
    # the made-up items exist in neither world database: MaNGOS Zero itself would delete them
    assert "99999" not in body
    preflight = " ".join(p["text"] for p in report(migrated)["preflight"])
    assert "4 items use item templates that exist in neither" in preflight
    assert "talents were reset" in sent[5][1] and "removed" not in sent[5][1] and sent[5][2] == 0


def test_removed_spells_merged_ranks_and_action_buttons(migrated):
    # Scorpid Sting rank 2 becomes rank 1, which TBC kept: the character had only rank 2
    assert rows(migrated, "SELECT spell FROM character_spell WHERE guid = 1") == [(SCORPID_STING_1,), (12294,)]
    notes = report(migrated)["tables"]["character_spell"]["notes"]
    assert notes["spell rank merged in The Burning Crusade: replaced by the rank that was kept"] == 1
    buttons = {button: (action, kind) for button, action, kind in
               rows(migrated, "SELECT button, action, type FROM character_action WHERE guid = 1")}
    assert buttons == {0: (SCORPID_STING_1, ACTION_SPELL),          # rank 2 -> the rank TBC kept
                       2: (HEROIC_STRIKE, ACTION_SPELL),
                       3: (HEARTHSTONE, ACTION_ITEM),
                       4: (DENTED_BUCKLER_M1, ACTION_ITEM)}         # renumbered item
    assert rows(migrated, "SELECT spell FROM pet_spell") == [(BITE,)]


def test_talents_guilds_petitions_and_names(migrated):
    spells = set(rows(migrated, "SELECT guid, spell FROM character_spell WHERE guid IN (1, 2)"))
    assert spells == {(1, SCORPID_STING_1), (1, 12294), (2, 17778), (2, 686)}
    hunter = {spell for (spell,) in rows(migrated, "SELECT spell FROM character_spell WHERE guid = 5")}
    assert hunter == MARKSMAN_1_12 - {IMPROVED_SCORPID_STING}       # MaNGOS One resets the rest at login
    ranks = dict(rows(migrated, "SELECT rid, rights FROM guild_rank"))
    assert ranks == {0: 0xFF1FF, 1: 0x1F1FF, 2: 0x43}
    assert rows(migrated, "SELECT type FROM petition") == [(9,)]
    assert rows(migrated, "SELECT type FROM petition_sign") == [(9,)]
    names = {name for (name,) in rows(migrated, "SELECT name FROM ai_playerbot_names")}
    assert "Shortname" in names and "Thirteenchars" not in names
    assert max(len(n) for n in names) <= 12
    assert rows(migrated, "SELECT quest FROM character_queststatus") == [(migrated["quest"],)]


def test_world_state_is_not_carried_over(migrated):
    for table in ("creature_respawn", "character_instance", "character_aura"):
        assert rows(migrated, f"SELECT COUNT(*) FROM {table}") == [(0,)]
    assert rows(migrated, "SELECT guid FROM corpse") == [(2,)]


def test_realmd_update_raises_expansion_and_counts_characters(migrated, tmp_path):
    template = os.environ.get("MEVO_REALMD_TEMPLATE", "realmd")       # only its table structure is read
    conn = connect(settings())
    if template not in {name for (name,) in query(conn, "SHOW DATABASES")}:
        pytest.skip(f"no realm database `{template}` to copy the structure from")
    realmd = new_name("realmd")
    cur = conn.cursor()
    try:
        cur.execute(f"CREATE DATABASE {q(realmd)}")
        for table in ("account", "realmlist", "realmcharacters"):
            cur.execute(f"CREATE TABLE {q(realmd)}.{q(table)} LIKE {q(template)}.{q(table)}")
        add = Inserter(conn, realmd)
        for account, expansion in ((1, 0), (2, 0), (3, 2), (9, 0)):        # 3 already has a later expansion
            add("account", id=account, username=f"test{account}", expansion=expansion)
        add("realmlist", id=2, name="MaNGOS One")
        add("realmcharacters", realmid=2, acctid=1, numchars=7)
        conn.commit()
        from lib.db import MysqlTools
        from lib.realm import update_realmd
        raised, _ = update_realmd(conn, MysqlTools(settings()), realmd, migrated["target"], 2, 1,
                                  backup_dir=str(tmp_path), log=lambda *_: None)
        assert raised == 2                                               # accounts 1 and 2; 9 has no characters
        assert dict(query(conn, f"SELECT id, expansion FROM {q(realmd)}.account")) == {1: 1, 2: 1, 3: 2, 9: 0}
        counts = dict(query(conn, f"SELECT acctid, numchars FROM {q(realmd)}.realmcharacters WHERE realmid = 2"))
        assert counts == {1: 1, 2: 1, 3: 1, 4: 1, 5: 1}
        assert list(tmp_path.glob(f"{realmd}-*.sql"))                    # backed up first
    finally:
        cur.close()
        conn.close()
        drop_db(realmd)


def test_preflight_blocks_corrupt_items_escrow_and_wrong_versions(migrated, tmp_path):
    base = migrated["config"]
    runs = iter(range(100))

    def dry(**changes):
        """Dry run into a fresh target name; returns (exit code, pre-flight error texts)."""
        folder = tmp_path / str(next(runs))
        cfg = RunConfig(**{**base.__dict__, "dry_run": True, "report_dir": str(folder),
                           "target_db": new_name("never"), "options": Options(progress=False), **changes})
        code = run(cfg, UI(interactive=False))
        report = json.loads(next(folder.glob("*.json")).read_text(encoding="utf-8"))
        return code, " | ".join(p["text"] for p in report["preflight"] if p["level"] == "error")

    code, why = dry()
    assert code == 1 and "corrupt data" in why                      # item 111, without --allow-broken-items
    code, why = dry(source_db=migrated["target"])
    assert code == 1 and "MaNGOS One" in why                        # an M1 database is not an M0 source
    code, why = dry(options=Options(progress=False, allow_broken_items=True))
    assert (code, why) == (0, "")

    conn = connect(settings(), migrated["source"])
    cur = conn.cursor()
    cur.execute("INSERT INTO custody_ledger (id, idem_key, kind, role, state, owner_guid, beneficiary_guid, "
                "amount, item_guid, auction_id, created_time, resolved_time) "
                "VALUES (1, 'x', 0, 2, 0, 1, 2, 500, 0, 77, 0, 0)")
    conn.commit()
    conn.close()
    code, why = dry(options=Options(progress=False, allow_broken_items=True))
    assert code == 1 and "escrow" in why                            # gold stuck for an ended auction


def test_keep_talents_keeps_what_fits_the_tbc_trees(kept):
    assert kept["code"] == 0
    hunter = {spell for (spell,) in rows(kept, "SELECT spell FROM character_spell WHERE guid = 5")}
    assert hunter == MARKSMAN_KEPT
    at_login = dict(rows(kept, "SELECT guid, at_login FROM characters"))
    assert not at_login[5] & 4                       # kept talents: no reset at login
    assert at_login[1] & 4                           # Mortal Strike alone fits nowhere: full reset
    sent = letters(kept)
    assert "15 talent points did not fit and were refunded" in sent[5][1]
    assert "talents were reset" in sent[1][1]


def test_keep_removed_items_adds_the_template_to_the_world_database(kept):
    assert rows(kept, "SELECT item_template FROM character_inventory WHERE item = 116") == [(OVERSEERS_RING,)]
    assert packed.parse(dict(rows(kept, "SELECT guid, data FROM item_instance"))[116])[3] == OVERSEERS_RING
    conn = connect(settings())
    try:
        name = query(conn, f"SELECT name FROM {q(kept['world'])}.item_template WHERE entry = %s", (OVERSEERS_RING,))
    finally:
        conn.close()
    assert name == [("Overseer's Ring",)]
    report = json.loads(next(kept["reports"].glob("*.json")).read_text(encoding="utf-8"))
    assert "DELETE FROM" in report["details"]["World database changes"]
    body, money = letters(kept)[1][1:3]
    assert "Overseer's Ring" not in body and money == 0       # kept, so nothing to refund
    assert "99999" not in body                                 # unknown to both world databases: no letter line
