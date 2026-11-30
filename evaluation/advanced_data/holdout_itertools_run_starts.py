import itertools

import more_itertools as exported
from more_itertools import more


def test_first_and_next_results_do_not_prefetch_items_after_the_yield():
    consumed = []

    def source():
        for item in ([], [], [False], [False], []):
            consumed.append(item)
            yield item

    iterator = exported.run_starts(source())
    assert consumed == []
    assert next(iterator) == (0, []) and consumed == [[]]
    assert next(iterator) == (2, [False]) and consumed == [[], [], [False]]
    assert list(iterator) == [(4, [])]


def test_key_called_once_per_consumed_item_and_may_be_unhashable():
    calls = []

    def key(value):
        calls.append(value)
        return [value % 3]

    assert list(exported.run_starts(iter([4, 7, 2, 5, 7]), key=key)) == [(0, 4), (2, 2), (4, 7)]
    assert calls == [4, 7, 2, 5, 7]


def test_first_item_of_an_infinite_constant_run_is_available():
    source = itertools.repeat(None)
    assert next(exported.run_starts(source)) == (0, None)
    assert list(exported.run_starts(iter(()))) == []


def test_wildcard_exports_are_unchanged():
    assert getattr(exported, "run_starts", None) is more.run_starts
    assert "run_starts" not in more.__all__
