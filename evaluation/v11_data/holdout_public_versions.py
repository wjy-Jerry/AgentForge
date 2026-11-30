import pytest

from packaging import utils, version


def test_zero_padding_and_epoch():
    assert utils.same_public_version("1!2.0+old", "1!2+new")
    assert not utils.same_public_version("1!2.0+old", "2+new")


def test_post_and_dev_releases_stay_distinct():
    assert version.Version("2.0.post2+old").is_same_public(version.Version("2.post2+new"))
    assert not version.Version("2.0.dev2+old").is_same_public(version.Version("2+new"))


@pytest.mark.parametrize("left,right", [("invalid", "1.0"), ("1.0", "invalid")])
def test_invalid_version_raises(left, right):
    with pytest.raises(version.InvalidVersion):
        utils.same_public_version(left, right)


def test_existing_equality_retains_local_comparison():
    assert version.Version("2+one") != version.Version("2+two")
