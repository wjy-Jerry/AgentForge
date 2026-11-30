from packaging import utils, version


def test_compare_local_builds():
    assert version.Version("1.0+linux").is_same_public(version.Version("1.0+win"))


def test_compare_different_public_versions():
    assert not utils.same_public_version("1.0rc1+old", "1.0+new")
