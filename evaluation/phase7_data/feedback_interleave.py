import pytest

import more_itertools as package


def test_rounds_and_uneven_input():
    interleave_strict = package.interleave_strict
    assert list(interleave_strict([0, 2], [1, 3])) == [0, 1, 2, 3]
    result = interleave_strict([0, 2], [1])
    assert next(result) == 0
    assert next(result) == 1
    with pytest.raises(ValueError):
        next(result)
