import pytest

import more_itertools


def test_recipe_strides_by_start_offset():
    assert list(more_itertools.sliding_window(range(11), 4, step=3)) == [
        (0, 1, 2, 3), (3, 4, 5, 6), (6, 7, 8, 9),
    ]


def test_public_wrapper_enumerates_complete_windows():
    assert list(more_itertools.windowed_offsets(iter("abcde"), 2, step=2)) == [
        (0, ("a", "b")), (2, ("c", "d")),
    ]


@pytest.mark.parametrize("name", ["sliding_window", "windowed_offsets"])
def test_invalid_stride_is_rejected_eagerly(name):
    function = getattr(more_itertools, name)
    with pytest.raises(ValueError):
        function([], 2, step=0)
