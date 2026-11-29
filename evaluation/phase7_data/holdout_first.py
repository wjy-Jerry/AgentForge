import importlib

import more_itertools as package


def test_public_name_is_explicit_and_shared():
    internal = importlib.import_module("more_itertools.more")
    assert package.first_or_none is internal.first_or_none
    assert "first_or_none" not in internal.__all__


def test_first_none_and_single_pull():
    visited = []

    def source():
        visited.append(1)
        yield None
        raise AssertionError("read past the first element")

    assert package.first_or_none(source()) is None
    assert visited == [1]


def test_unmodified_values_and_empty():
    item = object()
    assert package.first_or_none([item]) is item
    assert package.first_or_none(iter(())) is None
