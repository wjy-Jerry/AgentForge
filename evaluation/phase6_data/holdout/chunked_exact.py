import importlib
from itertools import count, islice

import pytest

import more_itertools as package


def test_new_api_has_one_identity_and_respects_wildcard_contract():
    module = importlib.import_module("more_itertools.more")
    assert package.chunked_exact is module.chunked_exact
    assert "chunked_exact" not in module.__all__


def test_finite_prefix_of_infinite_source_remains_lazy():
    pulled = []

    def stream():
        for item in count(10):
            if item >= 16:
                raise AssertionError("Request consumed more than two chunks")
            pulled.append(item)
            yield str(item)

    candidates = package.chunked_exact(stream(), 3)
    assert pulled == []
    assert list(islice(candidates, 2)) == [["10", "11", "12"], ["13", "14", "15"]]
    assert len(pulled) == 6


def test_tuple_source_yields_lists_and_does_not_pad():
    assert list(package.chunked_exact(("r", "g", "b"), 1)) == [["r"], ["g"], ["b"]]
    with pytest.raises(ValueError):
        list(package.chunked_exact(("o", "p", "q"), 4))


def test_negative_width_is_rejected_at_call_time_even_for_empty_source():
    with pytest.raises(ValueError):
        package.chunked_exact(iter(()), -11)
