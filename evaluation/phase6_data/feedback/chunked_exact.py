import importlib
from collections.abc import Iterator

import pytest

import more_itertools


def test_chunked_exact_is_a_public_lazy_wrapper():
    implementation = importlib.import_module("more_itertools.more")
    chunked_exact = more_itertools.chunked_exact
    assert chunked_exact is implementation.chunked_exact
    assert "chunked_exact" not in implementation.__all__
    visited = []

    def source():
        for number in range(5):
            visited.append(number)
            yield number

    result = chunked_exact(source(), 2)
    assert isinstance(result, Iterator)
    assert visited == []
    assert next(result) == [0, 1]
    assert next(result) == [2, 3]
    with pytest.raises(ValueError):
        next(result)
    assert list(chunked_exact([], 3)) == []


@pytest.mark.parametrize("size", [0, -2])
def test_size_validation_is_eager(size):
    with pytest.raises(ValueError):
        more_itertools.chunked_exact([1, 2], size)
