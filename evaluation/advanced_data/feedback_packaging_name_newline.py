import pytest

from packaging import utils


def test_validation_rejects_trailing_newline():
    with pytest.raises(utils.InvalidName):
        utils.canonicalize_name("Demo_Project\n", validate=True)


def test_normalized_name_rejects_trailing_newline():
    assert not utils.is_normalized_name("demo-project\n")
