import pytest

from lib.formats import player_data

HUMAN, ORC, TAUREN = 1, 2, 6


def test_grand_marshal_gets_every_alliance_rank_title():
    assert player_data.pvp_rank_titles(18, HUMAN) == list(range(1, 15))


def test_high_warlord_gets_every_horde_rank_title():
    assert player_data.pvp_rank_titles(18, ORC) == list(range(15, 29))


def test_highest_title_only():
    assert player_data.pvp_rank_titles(8, TAUREN, all_ranks=False) == [18]   # rank 4: Senior Sergeant


def test_first_positive_rank_is_private():
    assert player_data.pvp_rank_titles(5, HUMAN) == [1]


@pytest.mark.parametrize("rank", [0, 1, 4])
def test_no_rank_or_dishonorable_rank_gives_no_title(rank):
    assert player_data.pvp_rank_titles(rank, HUMAN) == []


def test_known_titles_mask():
    assert player_data.known_titles(range(1, 15), 2) == f"{0x7FFE} 0 "
    assert player_data.known_titles([28], 2) == f"{1 << 28} 0 "
    assert player_data.known_titles([], 2) == "0 0 "
    with pytest.raises(ValueError):
        player_data.known_titles([64], 2)


def test_vanilla_only_talents_are_found():
    dropped = player_data.talents_dropped_between(0, 1)
    warrior, warlock = dropped[1], dropped[9]
    assert 12678 in warrior          # Stance Mastery: a vanilla talent, not a TBC talent
    assert 12294 not in warrior      # Mortal Strike: still a talent, MaNGOS One resets it itself
    assert 17806 in warlock
    assert sum(len(s) for s in dropped.values()) == 71


# A level 39 vanilla hunter with 30 points in Marksmanship: Improved Concussive Shot 5/5, Lethal
# Shots 5/5, Aimed Shot, Improved Arcane Shot 1/5, Barrage 1/3, Mortal Shots 5/5, Improved Scorpid
# Sting 3/3, Hawk Eye 3/3, Scatter Shot, Ranged Weapon Specialization 5/5
HUNTER = 3
MARKSMAN_1_12 = {19415, 19431, 19434, 19454, 19461, 19490, 19494, 19500, 19503, 19511}


def test_vanilla_talents_count_their_points():
    assert sum(player_data.TalentTrees(0).learned(MARKSMAN_1_12, HUNTER).values()) == 30


def test_tbc_keeps_the_part_of_a_vanilla_build_that_fits_its_trees():
    kept = player_data.TalentTrees(1).carry_over(MARKSMAN_1_12, HUNTER, 39, {})
    # TBC moved Hawk Eye (19500) to Survival and dropped Improved Scorpid Sting (19494), so the
    # upper Marksmanship tiers lose the points they stood on
    assert kept.points == 15
    assert kept.keep == {19415, 19431, 19434, 19454, 19500}
    assert kept.drop == {19461, 19490, 19503, 19511}
    assert kept.add == set()


def test_nothing_is_kept_beyond_the_points_of_the_level():
    assert player_data.TalentTrees(1).carry_over(MARKSMAN_1_12, HUNTER, 20, {}) is None     # 11 points


def test_nothing_is_kept_when_no_talent_fits():
    assert player_data.TalentTrees(1).carry_over({12294}, 1, 60, {}) is None    # Mortal Strike alone


def synthetic_trees(*talents):
    trees = player_data.TalentTrees.__new__(player_data.TalentTrees)
    trees.tree_class, trees.talents, trees.rank_of, trees.teaches = {1: HUNTER}, {}, {}, {}
    for talent in talents:
        trees.talents[talent.id] = talent
        for rank, spell in enumerate(talent.ranks, 1):
            trees.rank_of[spell] = (talent.id, rank)
    return trees


T = player_data.Talent
TREES = synthetic_trees(
    T(1, 1, 0, (101, 102, 103, 104, 105), 0, 0),
    T(2, 1, 1, (201, 202), 0, 0),
    T(3, 1, 1, (301,), 1, 5),                       # needs talent 1 at rank 5
    T(4, 1, 2, (401,), 0, 0),
    T(5, 1, 0, (501, 502, 503, 504, 505), 0, 0),
)


def test_tier_rule_counts_only_points_in_lower_tiers():
    assert TREES.legal({1: 5, 2: 2, 3: 1, 4: 1}) == {1: 5, 2: 2, 3: 1}       # tier 2 needs 10, has 8


def test_prerequisite_must_have_its_rank():
    assert TREES.legal({1: 3, 5: 5, 3: 1}) == {1: 3, 5: 5}


def test_taught_spells_follow_their_talent():
    kept = TREES.carry_over({105, 202, 301, 401, 9002}, HUNTER, 20, {301: [9001], 401: [9002]})
    assert kept.keep == {105, 202, 301}
    assert kept.drop == {401, 9002}                 # 401 does not fit; what it taught goes with it
    assert kept.add == {9001}                       # what a kept talent teaches is added if missing


@pytest.mark.parametrize("level,points", [(1, 0), (9, 0), (10, 1), (39, 30), (60, 51), (70, 61)])
def test_talent_points_per_level(level, points):
    assert player_data.talent_points_for_level(level) == points


def test_spell_ranks_tbc_merged_point_at_the_rank_it_kept():
    changes = player_data.spell_changes(0, 1)
    assert 14275 in changes.removed and changes.merged_ranks[14275] == 3043     # Scorpid Sting rank 2
    assert 3043 not in changes.removed and 133 not in changes.removed           # rank 1, Fireball
    assert 2970 in changes.removed and 2970 not in changes.merged_ranks         # Detect Invisibility


def test_tbc_client_still_knows_some_removed_items():
    items = player_data.client_items(1)
    assert 1189 in items                             # Overseer's Ring: gone from the TBC world database
    assert 999999 not in items and 0 not in items


def test_id_ranges():
    ranges = player_data.IdRanges([[1, 3], [10, 10]])
    assert [v for v in range(0, 12) if v in ranges] == [1, 2, 3, 10]


def test_trainer_ranks_and_taught_spells_follow_their_talent():
    tbc = player_data.TalentTrees(1)
    assert {21551, 21552, 21553, 25248, 30330} <= tbc.followers(12294)        # Mortal Strike ranks 2-6
    assert {33878, 33876, 33986, 33987, 33982, 33983} <= tbc.followers(33917)  # Mangle: bear, cat and their ranks
    assert tbc.followers(12282) == set()                                        # Improved Heroic Strike


def test_wotlk_talent_trees_and_skills():
    wotlk = player_data.TalentTrees(2)
    assert wotlk.rank_of[12294] == (135, 1)                                     # Mortal Strike
    assert wotlk.talents[135].tier == 6
    skills = player_data.client_skills(2)
    assert 43 in skills and 40 not in skills                                    # Swords; Poisons is gone


def test_spell_changes_tbc_to_wotlk():
    changes = player_data.spell_changes(1, 2)
    assert changes.merged_ranks[9578] == 586                                    # Fade
    assert 12807 in changes.removed                                             # Improved Disarm rank 3
    assert 1044 in changes.renamed                                              # Blessing -> Hand of Freedom


def test_cataclysm_and_mop_data():
    assert player_data.TalentTrees.exists(3) and not player_data.TalentTrees.exists(4)
    cata = player_data.TalentTrees(3)
    assert 19596 in cata.pet_talents and 12294 not in cata.rank_of             # Mortal Strike: no talent in 4.3.4
    assert player_data.spell_changes(2, 3).merged_ranks[21551] == 12294           # only rank 1 remains
    assert 633 not in player_data.client_skills(3)                                # Lockpicking
    honor = player_data.client_currencies(3)[392]
    assert honor.precision == 100 and honor.total_cap == 400000
    assert player_data.client_currencies(3)[241].precision == 1                   # Champion's Seal
    assert player_data.client_currencies(4)[81].name == "Epicurean's Award"
