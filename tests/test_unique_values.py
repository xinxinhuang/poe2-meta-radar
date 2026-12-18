"""The curated guide for valuable unique modifiers."""

from radar import unique_values


def test_constricting_command_key_modifier_is_highlighted_for_any_roll():
    lines = ["+93 to maximum Life", "+13 to all Attributes", "8.9 Life Regeneration per second", "Require 4 fewer enemies to be Surrounded"]
    notes = unique_values.highlights("Constricting Command", lines)
    assert list(notes) == ["Require 4 fewer enemies to be Surrounded"]
    assert notes[lines[-1]]["value"] == "key" and notes[lines[-1]]["label"] == "Key modifier"
    assert "Surrounded bonuses" in notes[lines[-1]]["why"]
    # Another roll of the same modifier and another item's line are matched by wording, not by this item's number.
    assert list(unique_values.highlights("Constricting Command", ["Require 2 fewer enemies to be Surrounded"])) == ["Require 2 fewer enemies to be Surrounded"]
    assert unique_values.highlights("Some Other Unique", lines) == {}


def test_only_the_valued_corruption_enchantments_get_a_good_roll_note():
    lines = ["15% increased Area of Effect", "+27 to Spirit", "+18% to Fire Resistance", "Unwavering Stance", "Bonded: 50% reduced Slowing Potency of Debuffs on You"]
    notes = unique_values.corrupted_highlights(lines)
    assert list(notes) == lines[:2]
    assert all(note["value"] == "good" and note["label"] == "Valuable corrupted mod" for note in notes.values())
    assert "More area" in notes[lines[0]]["why"] and "More Spirit" in notes[lines[1]]["why"]
    assert unique_values.corrupted_highlights(["+50 to Strength"]) == {}


def test_the_reversed_trade_value_is_marked_only_for_the_curated_modifier():
    codes = {"require # fewer enemies to be surrounded": 2267564181, "# to spirit": 3981240776, "# to maximum life": 3299347043}
    assert unique_values.inverted_codes(codes) == {2267564181}
