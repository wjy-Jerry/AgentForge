import hashlib
import subprocess

import pytest

from evaluation.structural_retrieval import BASELINE, compare
from harness.knowledge import CodeKnowledge
from harness.structural_context import StructuralIndex, search


def test_symbol_span_and_relative_dependency_are_retrieved():
    source = [
        ("src/api.py", b"from .store import put\n\n@route\nasync def submit_order(request):\n    return put(request)"),
        ("src/store.py", b"def put(request):\n    return request"),
        ("src/other.py", b"# submit_order submit_order"),
    ]
    index = StructuralIndex(source, source="git", commit_sha="a" * 40)
    matches = index.search("submit_order", 3, unique_files=True)
    first = matches[0]
    assert (first["path"], first["symbol"], first["lines"]) == ("src/api.py", "submit_order", "3-5")
    assert first["digest"] == hashlib.sha256(source[0][1]).hexdigest()
    assert first["commit_sha"] == "a" * 40
    assert [(row["path"], row.get("via")) for row in matches if row["relation"] == "import"] == [
        ("src/store.py", "src/api.py"),
    ]
    assert not any(row["relation"] == "import" for row in index.search("submit_order", 3, include_dependencies=False))
    assert not index.search("unrelatedXYZ")


def test_workspace_provenance_changes_and_handles_invalid_python(tmp_path):
    source = tmp_path / "src"
    source.mkdir()
    file = source / "items.py"
    file.write_text("def inventory_symbol(:", encoding="utf-8")
    first, = search(tmp_path, "inventory_symbol")
    file.write_text("def inventory_symbol():\n    return 2", encoding="utf-8")
    second, = search(tmp_path, "inventory_symbol", limit=1)
    assert (first["symbol"], second["symbol"]) == ("", "inventory_symbol")
    assert first["workspace_version"] != second["workspace_version"]
    assert "commit_sha" not in first


def test_snapshot_does_not_read_uncommitted_work(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args):
        return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()

    git("-c", "core.longpaths=true", "init", "--template=")
    git("config", "core.longpaths", "true")
    git("config", "user.email", "test@example.invalid")
    git("config", "user.name", "Local Test")
    (repo / "app").mkdir()
    file = repo / "app" / "handlers.py"
    file.write_text("def immutable_handler():\n    return 'committed'\n", encoding="utf-8")
    git("add", "app/handlers.py")
    git("commit", "-m", "fixture")
    commit = git("rev-parse", "HEAD")
    file.write_text("def uncommitted_handler():\n    return 'dirty'\n", encoding="utf-8")
    knowledge = CodeKnowledge(tmp_path / "context.sqlite", repo)
    result = knowledge.search_structural(commit, "immutable_handler", 1)[0]
    assert result["commit_sha"] == commit and "committed" in result["text"]
    assert "dirty" not in result["text"]
    assert knowledge.structural_index(commit) is knowledge.structural_index(commit)
    with pytest.raises(ValueError, match="exact Git"):
        knowledge.structural_index("HEAD")


def test_fixed_provenance_and_per_replication_evidence(tmp_path):
    report = compare(CodeKnowledge(tmp_path / "context.sqlite"), top_k=5, repeats=2,
                     judgments=(("identifier", "records_roundtrip", ("harness/acceptance.py",)),))
    assert report["commit"] == BASELINE
    assert report["files"] > 20 and not report["truncated"]
    results = report["measurements"][0]["results"]
    assert all(len(result["samples_ns"]) == 2 for result in results.values())
    assert results["ast"]["ranks"][0]["commit_sha"] == BASELINE
    assert results["ast"]["reciprocal_rank_at_k"] == 1
