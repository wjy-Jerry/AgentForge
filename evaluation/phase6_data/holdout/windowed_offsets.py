from itertools import count, islice

import pytest

import more_itertools


@pytest.mark.parametrize(
    "length,width,step",
    [(0, 1, 2), (3, 5, 2), (7, 1, 3), (9, 3, 1), (21, 3, 7), (90, 22, 23)],
)
def test_complete_windows_match_indexed_contract(length, width, step):
    values = tuple(range(length))
    expected = [(offset, values[offset:offset + width]) for offset in range(0, length - width + 1, step)]
    assert list(more_itertools.sliding_window(iter(values), width, step=step)) == [
        window for _, window in expected
    ]
    assert list(more_itertools.windowed_offsets(iter(values), width, step=step)) == expected


def test_unbounded_input_can_produce_bounded_prefix():
    pulled = []

    def values():
        for item in count():
            if item >= 11:
                raise AssertionError("Read past the requested prefix")
            pulled.append(item)
            yield item

    iterator = more_itertools.windowed_offsets(values(), 3, step=4)
    assert list(islice(iterator, 3)) == [(0, (0, 1, 2)), (4, (4, 5, 6)), (8, (8, 9, 10))]
    assert pulled == list(range(11))


@pytest.mark.parametrize("name", ["sliding_window", "windowed_offsets"])
@pytest.mark.parametrize("width,step", [(-2, 3), (4, -9)])
def test_validation_precedes_source_consumption(name, width, step):
    def source():
        raise AssertionError("Invalid arguments should not advance the source")
        yield

    with pytest.raises(ValueError):
        getattr(more_itertools, name)(source(), width, step=step)
