from collections.abc import Iterator

import pytest

from more_itertools import sliced


@pytest.mark.parametrize("size", [0, -1, -17])
@pytest.mark.parametrize("strict", [False, True])
def test_invalid_size_is_rejected_eagerly(size, strict):
    with pytest.raises(ValueError):
        sliced("abcdef", size, strict=strict)


def test_valid_sizes_preserve_type_laziness_and_strict_contract():
    result = sliced((1, 2, 3), 2)
    assert isinstance(result, Iterator)
    assert list(result) == [(1, 2), (3,)]
    result = sliced("abc", 2, strict=True)
    assert next(result) == "ab"
    with pytest.raises(ValueError):
        next(result)
