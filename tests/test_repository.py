import subprocess

import pytest

from harness.repository import MAX_FILES, MAX_PROFILE_FILES, Repository, is_source_path, validate_repository_path


def _git(root, *command, input_data=None):
    return subprocess.run(["git", "-c", "core.longpaths=true", "-C", str(root), *command], input=input_data,
                          capture_output=True, check=True).stdout.decode().strip()


def _commit(root):
    _git(root, "add", "--all")
    _git(root, "-c", "user.email=repo@example.invalid", "-c", "user.name=Fixture", "commit", "-qm", "fixture")
    return _git(root, "rev-parse", "HEAD")


@pytest.fixture()
def imported(tmp_path_factory):
    checkout = tmp_path_factory.mktemp("repo") / "original"
    checkout.mkdir()
    _git(checkout, "init", "-q")
    files = {
        "src/sample/__init__.py": "",
        "src/sample/services.py": "def doubled(number):\n    return number * 2\n",
        "src/sample/api.py": "from sample.services import doubled\n\ndef count_items(items):\n    return doubled(len(items))\n",
        "tests/test_count.py": "from sample.api import count_items\n\ndef test_count():\n    assert count_items([]) == 0\n",
        "pyproject.toml": "[tool.pytest.ini_options]\npythonpath = ['src']\n",
        "LICENSE": "A sample license notice.\n",
        ".env": "DUMMY_VALUE=not-for-import\n",
        "tests/fixtures/credential.json": "{}\n",
        "opaque.bin": "\0",
    }
    for path, text in files.items():
        target = checkout / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")
    commit = _commit(checkout)
    return checkout, commit


def test_snapshot_is_pinned_and_leaves_original_files_untouched(imported):
    checkout, commit = imported
    dirty = checkout / "src/sample/services.py"
    dirty.write_text("print('different working tree')\n", encoding="utf-8")
    (checkout / "stream.py").write_text("# untracked\n", encoding="utf-8")
    repo = Repository(checkout, commit)
    destination = repo.snapshot(checkout.parent / "snapshot")
    assert (destination / "src/sample/services.py").read_bytes() == b"def doubled(number):\n    return number * 2\n"
    assert dirty.read_text(encoding="utf-8") == "print('different working tree')\n"
    assert ".env" not in repo.files
    assert "tests/fixtures/credential.json" not in repo.files
    assert not (destination / ".git").exists()
    assert not (destination / "stream.py").exists()
    assert not (destination / "opaque.bin").exists()
    with pytest.raises(ValueError, match="outside"):
        repo.snapshot(checkout / "unsafe")
    with pytest.raises(ValueError, match="empty"):
        repo.snapshot(destination)


def test_repository_map_and_retrieval_have_commit_and_line_provenance(imported):
    checkout, commit = imported
    repo = Repository(checkout, commit)
    overview = repo.overview()
    assert overview["commit_sha"] == commit
    assert overview["test_entrypoint"] == "pytest"
    assert overview["tests"] == ["tests/test_count.py"]
    assert overview["configs"] == ["pyproject.toml"]
    module = next(module for module in overview["modules"] if module["path"] == "src/sample/api.py")
    assert module["symbols"] == [{"name": "count_items", "line": 3}]
    assert module["imports"] == ["src/sample/services.py"]
    assert repo.dependencies("src/sample/services.py")["imported_by"] == ["src/sample/api.py"]
    row = repo.read("src/sample/services.py", start=2, limit=1)
    assert row["start"] == row["end"] == 2 and row["commit_sha"] == commit
    assert "return number * 2" in row["text"] and len(row["digest"]) == 64
    for method in ("structural", "fts5"):
        hit = repo.search("count_items", method=method)[0]
        assert hit["path"] == "src/sample/api.py" and hit["commit_sha"] == commit
        assert hit["start"] >= 1 and len(hit["digest"]) == 64
    with pytest.raises(ValueError, match="outside"):
        repo.read(".env")


def test_source_file_limit_is_bounded_and_does_not_truncate_snapshot(imported):
    checkout, commit = imported
    for index in range(MAX_FILES):
        (checkout / f"source_{index}.py").write_text("value = 1\n", encoding="utf-8")
    larger_commit = _commit(checkout)
    expected = MAX_FILES + len(Repository(checkout, commit).files)
    with pytest.raises(ValueError, match="source import budget"):
        Repository(checkout, larger_commit)
    assert len(Repository(checkout, larger_commit, file_limit=expected).files) == expected
    with pytest.raises(ValueError, match="outside the supported range"):
        Repository(checkout, larger_commit, file_limit=MAX_PROFILE_FILES + 1)


@pytest.mark.parametrize("path", [
    "../main.py", "/main.py", "C:/main.py", "src\\main.py", "a//b.py", "a/../b.py",
    "nul.py", "foo/COM1.txt", "foo/a. /main.py", "foo/new\nline.py",
])
def test_nonportable_paths_are_rejected(path):
    with pytest.raises(ValueError, match="portable"):
        validate_repository_path(path)


def test_supported_sources_exclude_hidden_and_credential_paths():
    assert is_source_path("tests/fixtures/data.json")
    assert is_source_path(".coveragerc")
    assert not is_source_path(".env.production")
    assert not is_source_path("lib/.private/internal.py")
    assert not is_source_path("settings/secrets.toml")
    assert not is_source_path("api-key.txt")


def test_git_import_rejects_links_and_non_commit_objects(imported):
    checkout, commit = imported
    blob = _git(checkout, "hash-object", "-w", "--stdin", input_data=b"../elsewhere")
    with pytest.raises(ValueError, match="commit object"):
        Repository(checkout, blob)
    with pytest.raises(ValueError, match="full lowercase"):
        Repository(checkout, commit[:10])
    _git(checkout, "update-index", "--add", "--cacheinfo", f"120000,{blob},link.py")
    _git(checkout, "-c", "user.email=repo@example.invalid", "-c", "user.name=Fixture", "commit", "-qm", "symlink")
    with pytest.raises(ValueError, match="unsupported Git entry"):
        Repository(checkout, _git(checkout, "rev-parse", "HEAD"))


def test_git_nor_model_can_swap_pinned_blob_for_working_tree(imported):
    checkout, first = imported
    target = checkout / "src/sample/services.py"
    target.write_text("def alternate():\n    return 0\n", encoding="utf-8")
    second = _commit(checkout)
    _git(checkout, "replace", first, second)
    assert "doubled" in Repository(checkout, first).read("src/sample/services.py")["text"]
