import pytest

from more_itertools import sliced


class TrackedSequence:
    def __init__(self):
        self.data = ("north", "south", "east", "west", "center")
        self.accesses = []

    def __getitem__(self, key):
        self.accesses.append(key)
        return self.data[key]


@pytest.mark.parametrize("n", [-9, 0])
def test_invalid_size_is_detected_without_slicing(n):
    source = TrackedSequence()
    with pytest.raises(ValueError):
        sliced(source, n)
    assert source.accesses == []


def test_valid_size_slices_incrementally_and_keeps_sequence_type():
    source = TrackedSequence()
    iterator = sliced(source, 3)
    assert source.accesses == []
    assert next(iterator) == ("north", "south", "east")
    assert len(source.accesses) == 1
    assert list(iterator) == [("west", "center")]
    assert list(sliced(b"1234", 1, strict=True)) == [b"1", b"2", b"3", b"4"]


def test_empty_strict_result_and_final_slice_behavior():
    assert list(sliced([], 37, strict=True)) == []
    iterator = sliced(list(range(8)), 3, strict=True)
    assert [next(iterator), next(iterator)] == [[0, 1, 2], [3, 4, 5]]
    with pytest.raises(ValueError):
        next(iterator)
