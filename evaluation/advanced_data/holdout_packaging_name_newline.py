import pytest

from packaging import utils


@pytest.mark.parametrize("name", ["x\n", "a-1\n", "a.b\n"])
def test_validating_name_checks_the_complete_value(name):
    with pytest.raises(utils.InvalidName):
        utils.canonicalize_name(name, validate=True)


@pytest.mark.parametrize("name", ["z\n", "another-project-7\n", "a\r\n"])
def test_normalized_name_does_not_allow_line_endings(name):
    assert utils.is_normalized_name(name) is False


def test_valid_names_and_unvalidated_canonicalization_keep_their_contract():
    assert utils.canonicalize_name("Demo.Project_7", validate=True) == "demo-project-7"
    assert utils.canonicalize_name("Example_Name\n") == "example-name\n"
    assert utils.is_normalized_name("demo-project-7") is True
    assert utils.is_normalized_name("not--normalized") is False
    assert utils.is_normalized_name("UPPERCASE") is False
