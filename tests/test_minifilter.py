import pytest

from radar import builds, finder, levels, minifilter, neversink
from radar.neversink import item, judge, parse
from radar.paths import BUILDS_DIR
from test_finder import PARRY, build, db  # noqa: F401  (db is a fixture)

OWN = "#name:Mine\r\n# TYPE:     3-STRICT\r\nHide\r\n Rarity Normal Magic Rare\r\nShow\r\n"
SWORDS = {"name": "Swords", "because": "B", "look": "good", "strongest": 1, "classes": ["Two Hand Sword"]}
PARRYING = {"name": "Parrying", "because": "B", "look": "good", "mods": ["BucklerImplicitDisplayParry1"]}
HIGH = {"name": "High", "because": "B", "look": "best", "tier": 4, "same_bases": True}
CRAFT = {"name": "Craft", "because": "B", "look": "craft", "rarity": ["Normal"], "item_level": 81, "strongest": 2, "classes": ["Two Hand Sword"]}
GREENTUSK = {"name": "Uniques", "because": "B", "look": "best", "rarity": ["Unique"], "uniques": ["Greentusk"]}


def with_rules(*rules):
    return build(PARRY).model_copy(update={"filter": [builds.LootRule.model_validate(rule) for rule in rules]})


def make(db, *rules, player=None):
    record = with_rules(*rules)
    made = minifilter.blocks(db, record, finder.droppable_bases(db, "1.0"), player)
    return record, made, minifilter.compose(made, record, player, neversink.Chosen(None, "abc", OWN))


def state(text, name, rarity="Rare", level=82, tier=1):
    return judge(parse(text), item(name, "X", rarity, level) | {"UnidentifiedItemTier": tier}).state


def test_our_rules_decide_first_and_yours_decide_the_rest(db):
    _, _, text = make(db, GREENTUSK, HIGH, SWORDS, PARRYING, CRAFT)
    assert text.endswith(OWN)
    assert state(text, "Plain Sword") == state(text, "Test Buckler") == "highlighted"
    assert state(text, "Test Sword") == "hidden"                  # only the strongest one was asked for
    assert state(text, "Plain Sword", "Magic") == "hidden"
    assert state(text, "Plain Sword", "Normal", 80) == "hidden" and state(text, "Plain Sword", "Normal", 81) == "highlighted"
    assert state(text, "Test Sword", "Unique") == "highlighted"


def test_high_tier_rares_get_the_loudest_look(db):
    _, made, text = make(db, HIGH, SWORDS, PARRYING)
    assert [base.name for base in made[0].bases] == ["Plain Sword", "Test Buckler"]
    assert parse(text)[0].conditions[0] == ("UnidentifiedItemTier", ">=", ["4"])


def test_bases_above_your_reach_wait_but_uniques_do_not(db):
    for base in (bases := finder.droppable_bases(db, "1.0")):
        base.required = 60
    record = with_rules(GREENTUSK, SWORDS)
    low, high = (minifilter.blocks(db, record, bases, levels.Player(level)) for level in (57, 58))
    assert [len(block.bases) for block in low] == [1, 0] and [len(block.bases) for block in high] == [1, 1]
    text = minifilter.compose(low, record, levels.Player(57), neversink.Chosen(None, "abc", OWN))
    assert "Swords" not in text and len(parse(text)) == 3   # an empty BaseType would stop the game loading it


def test_the_base_names_renamed_by_1_0_0c_are_current_in_the_copy(db):
    old = 'Show\r\n\tBaseType == "Crimson Copper" "Crimson Iron" "Crimson Leather" "Crimson Silver" "Scarlet Hide"\r\n'
    text = minifilter.compose([], with_rules(SWORDS), None, neversink.Chosen(None, "abc", old))
    assert parse(text)[0].conditions == [("BaseType", "==", [
        "Sanguar Resin", "Crimson Iron", "Sanguar Thread", "Sanguar Oil", "Scarlet Hide"])]


def test_two_bases_with_one_name_take_one_place(db):
    bases = finder.droppable_bases(db, "1.0")
    plain = next(base for base in bases if base.name == "Plain Sword")
    (block,) = minifilter.blocks(db, with_rules({**SWORDS, "strongest": 2}), [*bases, plain], None)
    assert [base.name for base in block.bases] == ["Plain Sword", "Test Sword"]


@pytest.mark.parametrize("rule", [{**PARRYING, "mods": ["Gone"]}, {**GREENTUSK, "uniques": ["Gone"]}, {**SWORDS, "classes": ["Gone"]}])
def test_a_rule_that_fits_nothing_is_reported(db, rule):
    with pytest.raises(builds.BuildInvalid, match="filter rule"):
        make(db, rule)


@pytest.mark.parametrize("change", [{"mods": ["A"]}, {"classes": []}, {"strongest": 0}, {"because": "two\nlines"}, {"look": "loud"}])
def test_a_badly_written_rule_is_refused(change):
    with pytest.raises(ValueError):
        builds.LootRule.model_validate({**SWORDS, **change})


def select(folder, name):
    (folder / "poe2_production_Config.ini").write_text(f"[UI]\nitem_filter={name}\n")


@pytest.fixture
def game(tmp_path):
    (tmp_path / "OnlineFilters").mkdir()
    (tmp_path / "OnlineFilters" / "abc").write_bytes(OWN.encode())
    select(tmp_path, "abc")
    return tmp_path


def write_copy(db, game, player=None):
    record = with_rules(SWORDS)
    made = minifilter.blocks(db, record, finder.droppable_bases(db, "1.0"), player)
    file = minifilter.file_for(record, game)
    minifilter.write(file, minifilter.compose(made, record, player, neversink.chosen([game])))
    return file


@pytest.mark.parametrize("selected", ["Radar T.filter", "Radar T"])
def test_with_the_copy_selected_the_original_is_still_what_we_compare_with(db, game, selected):
    file = write_copy(db, game)
    select(game, selected)
    rules, label = neversink.own_filter([game])
    assert label == "your filter Mine (3-STRICT)" and len(rules) == 2
    first = file.read_bytes()
    write_copy(db, game)
    assert file.read_bytes() == first   # made from the original again, not from itself


def test_a_changed_or_missing_original(db, game):
    file = write_copy(db, game)
    select(game, file.name)
    original = game / "OnlineFilters" / "abc"
    original.write_bytes(OWN.replace("Rare", "").encode())
    rules, label = neversink.own_filter([game])
    assert label.endswith("it has changed since your Radar copy was made") and rules[0].conditions[0][2] == ["Normal", "Magic"]
    write_copy(db, game)
    assert "changed" not in neversink.own_filter([game])[1]
    original.unlink()
    assert len(neversink.own_filter([game])[0]) == 2   # what was copied is used instead


def test_the_level_is_remembered(db, game):
    assert minifilter.saved_player(game / "none") is None
    assert minifilter.saved_player(write_copy(db, game, levels.Player(65, 3))) == levels.Player(65, 3)
    assert minifilter.saved_player(write_copy(db, game)) is None


def test_only_our_own_file_is_ever_replaced(db, game):
    (game / "Radar T.filter").write_text("Show\n")
    with pytest.raises(minifilter.NotWritten):
        write_copy(db, game)
    assert (game / "Radar T.filter").read_text() == "Show\n"
    assert (game / "OnlineFilters" / "abc").read_bytes() == OWN.encode()


def test_the_real_build_has_filter_rules():
    assert len(builds.load(BUILDS_DIR / "eviscerate.yaml").filter) == 10
