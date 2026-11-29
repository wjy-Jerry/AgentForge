import importlib
from collections.abc import Iterator

import pytest

import more_itertools as package


def test_explicit_export_and_zero_inputs():
    internal = importlib.import_module("more_itertools.more")
    assert package.interleave_strict is internal.interleave_strict
    assert "interleave_strict" not in internal.__all__
    assert list(package.interleave_strict()) == []


def test_one_input_and_three_inputs():
    assert list(package.interleave_strict("abc")) == ["a", "b", "c"]
    assert list(package.interleave_strict([None], [False], [4])) == [None, False, 4]


def test_lazy_rounds_and_no_incomplete_output():
    reads = []

    def tracked():
        for value in ("r", "s"):
            reads.append(value)
            yield value

    result = package.interleave_strict(tracked(), iter([1]), iter([2, 3]))
    assert isinstance(result, Iterator)
    assert not reads
    assert [next(result), next(result), next(result)] == ["r", 1, 2]
    with pytest.raises(ValueError):
        next(result)
