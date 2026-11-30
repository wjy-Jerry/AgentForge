import more_itertools as exported
from more_itertools import more


def test_api_is_reexported_and_detects_adjacent_runs():
    assert exported.run_starts is more.run_starts
    assert list(exported.run_starts(iter("aababa"))) == [(0, "a"), (2, "b"), (3, "a"), (4, "b"), (5, "a")]


def test_key_compares_adjacent_values_and_retains_original_items():
    assert list(exported.run_starts(["A", "a", "B", "b", "A"], key=str.casefold)) == [(0, "A"), (2, "B"), (4, "A")]
