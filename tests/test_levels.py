import pytest

from radar.finder import Base
from radar.levels import Player, advise


def sword(name, required, damage):
    return Base(name, name, "Two Hand Sword", "Two Hand Swords", required,
                {"attack_time": 1000, "physical_damage_min": damage, "physical_damage_max": damage}, [], "", required)


SWORDS = [sword("Old", 58, 104), sword("Weak", 64, 90), sword("Next", 67, 107), sword("Great", 73, 136)]


def test_a_small_gain_is_searched_for_but_not_worth_waiting_for():
    advice = advise(SWORDS, Player(65, 2))
    assert advice.pick.name == "Next"
    assert "Old (level 58)" in advice.lines[0] and "no need to wait" in advice.lines[0]
    assert "Big jump at level 73: Great has 27% more base damage than Next" in advice.lines[1] and advice.jump == 73


def test_a_big_gain_within_reach_is_worth_waiting_for():
    advice = advise(SWORDS, Player(72, 1))
    assert advice.pick.name == "Great" and "worth the wait" in advice.lines[0] and advice.jump is None


@pytest.mark.parametrize("player, pick", [(Player(65, 0), "Old"), (Player(66, 0), "Old"), (Player(67, 0), "Next"), (Player(99, 0), "Great")])
def test_the_strongest_usable_one_wins_not_the_newest(player, pick):
    assert advise(SWORDS, player).pick.name == pick


def test_below_the_first_one_it_says_which_level_to_reach():
    advice = advise(SWORDS, Player(10, 2))
    assert advice.pick is None and advice.jump == 58


def test_things_with_no_damage_or_defence_do_not_break_it():
    ring = Base("Ring", "Ring", "Ring", "Rings", 1, {}, [], "", 5)
    assert advise([ring], Player(4, 1)).pick is ring
