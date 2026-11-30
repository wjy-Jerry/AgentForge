import subprocess

import pytest

from harness.repository import Repository
from harness.repository_localization import localize_repository


@pytest.fixture()
def repository(tmp_path):
    files = {
        "src/sample/api.py": "from sample.storage import measure\n\ndef gather(items):\n    return measure(items)\n",
        "src/sample/storage.py": "def measure(items):\n    result = list(items)\n    return result[0]\n",
        "src/sample/presentation.py": "def empty_display():\n    return 'empty display placeholder'\n",
        "other/internal.py": "def secret():\n    return 'outside edit scope'\n",
        "tests/test_public.py": "from sample.api import gather\n\ndef test_aggregate():\n    assert gather([]) == 0\n",
    }
    for path, value in files.items():
        checkout = tmp_path / path
        checkout.parent.mkdir(parents=True, exist_ok=True)
        checkout.write_bytes(value.encode())

    def git(*args):
        return subprocess.check_output(["git", "-c", "core.longpaths=true", "-C", str(tmp_path), *args],
                                       stderr=subprocess.PIPE, text=True).strip()

    git("init", "-q")
    git("add", "--all")
    git("-c", "user.email=fixture@example.invalid", "-c", "user.name=Fixture", "commit", "-qm", "fixture")
    return Repository(tmp_path, git("rev-parse", "HEAD"))


def test_public_frames_prioritize_a_source_region_over_issue_keywords(repository):
    issue = "Handle empty display placeholder"
    assert repository.search(issue)[0]["path"] == "src/sample/presentation.py"
    public = {
        "failures": ["tests.test_public::test_aggregate"],
        "diagnostic": "tests/test_public.py:4: in test_aggregate\n"
        "src/sample/api.py:4: in gather\n"
        'File "/tmp/repository/src/sample/storage.py", line 3, in measure\n'
        "E IndexError: ASSERTION_SENTINEL\nother/internal.py:1: in secret",
    }
    ranked = localize_repository(repository, issue, write_roots=("src/sample",), public_tests=public)
    assert ranked[0]["path"] == "src/sample/storage.py"
    assert ranked[0]["frame_line"] == 3
    assert ranked[0]["symbol"] == "measure"
    assert ranked[0]["start"] <= ranked[0]["frame_line"] <= ranked[0]["end"]
    assert "public_traceback" in ranked[0]["signals"]
    assert all(row["path"].startswith("src/sample/") and row["commit_sha"] == repository.commit for row in ranked)
    assert "ASSERTION_SENTINEL" not in str(ranked)


def test_exact_issue_paths_symbols_and_imported_files_have_distinct_receipts(repository):
    ranked = localize_repository(repository, "Adjust gather in src/sample/api.py.", write_roots=("src/sample",),
                                 limit=3)
    assert ranked == localize_repository(repository, "Adjust gather in src/sample/api.py.",
                                         write_roots=("src/sample",), limit=3)
    assert ranked[0]["path"] == "src/sample/api.py" and ranked[0]["symbol"] == "gather"
    assert {"issue_path", "issue_symbol"} <= set(ranked[0]["signals"])
    assert "imported_by_suspect" in next(row for row in ranked if row["path"] == "src/sample/storage.py")["signals"]
    assert len(ranked[0]["digest"]) == 64 and [row["rank"] for row in ranked] == list(range(1, len(ranked) + 1))


@pytest.mark.parametrize("failure", ["tests.test_public.TestFixture::test_aggregate", "::tests.test_public"])
def test_test_ids_point_to_source_imports_and_ignore_outside_frames(repository, failure):
    public = {
        "failures": [failure],
        "diagnostic": "src/sample/api.py:9999: in hallucinated\n"
        'File "/private/src/sample/api.py", line 1, in secret\n',
    }
    ranked = localize_repository(repository, "empty display placeholder", write_roots=("src/sample",),
                                 public_tests=public)
    source = next(row for row in ranked if row["path"] == "src/sample/api.py")
    assert "imported_by_failing_test" in source["signals"]
    assert "frame_line" not in source and "public_traceback" not in source["signals"]
