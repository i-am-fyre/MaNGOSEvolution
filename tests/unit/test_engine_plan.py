from lib.db import Column
from lib.engine import COPY, FOLD, NEW_TABLE, NOT_MIGRATED, SKIP, Rule, Step, plan_tables
from lib.validate import detect_character_version


def cols(*names):
    return [Column(n, "int(11)", False, "0", "") for n in names]


class Demo(Step):
    source_version, target_version = 0, 1

    def __init__(self):
        self.rules = {
            "characters": Rule(provides=("totalKills",), consumes={"stored_honorable_kills": "totalKills"}),
            "honor": Rule(FOLD, "merged"),
            "respawn": Rule(SKIP, "fresh world"),
        }


SOURCE = {
    "characters": cols("guid", "name", "stored_honorable_kills", "honor_standing"),
    "honor": cols("guid"),
    "respawn": cols("guid"),
    "custom_addon": cols("id"),
    "same": cols("a", "b"),
}
TARGET = {
    "characters": cols("guid", "name", "totalKills", "chosenTitle"),
    "respawn": cols("guid"),
    "arena_team": cols("id"),
    "same": cols("a", "b"),
}


def plans():
    return {p.table: p for p in plan_tables(Demo(), SOURCE, TARGET)}


def test_common_columns_are_copied_and_the_rest_reported():
    p = plans()["characters"]
    assert p.action == COPY
    assert p.columns == ["guid", "name", "totalKills"]
    assert p.dropped == ["honor_standing"]           # consumed columns are not "dropped"
    assert p.defaulted == ["chosenTitle"]


def test_unchanged_table_needs_no_rule():
    p = plans()["same"]
    assert (p.action, p.columns, p.dropped, p.defaulted) == (COPY, ["a", "b"], [], [])


def test_tables_without_a_target_are_reported_not_lost_silently():
    assert plans()["custom_addon"].action == NOT_MIGRATED
    assert plans()["honor"].action == FOLD


def test_skip_and_new_tables():
    assert plans()["respawn"].action == SKIP
    assert plans()["arena_team"].action == NEW_TABLE


def test_detect_character_version_from_columns():
    def schema(chars, members=("guid",)):
        return {"characters": cols(*chars), "group_member": cols(*members)}
    assert detect_character_version(schema(["guid", "honor_highest_rank"])) == 0
    assert detect_character_version(schema(["guid", "arenaPoints"])) == 1
    assert detect_character_version(schema(["guid", "arenaPoints", "specCount"])) == 2
    assert detect_character_version(schema(["guid", "primary_trees"], ["guid", "roles"])) == 3
    assert detect_character_version(schema(["guid", "primary_trees"])) == 4
    assert detect_character_version({}) is None
