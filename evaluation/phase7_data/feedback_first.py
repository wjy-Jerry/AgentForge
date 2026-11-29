import more_itertools as package


def test_default_and_falsy_values():
    first_or_none = package.first_or_none
    assert first_or_none([]) is None
    assert first_or_none(iter([0, 1])) == 0
