import json
import subprocess
import sys
from pathlib import Path

import pytest
from langgraph.store.sqlite import SqliteStore

from harness.memory_langgraph import MAX_RECORDS, LangGraphCatalog


def test_official_sqlite_store_reopens_in_a_second_process_and_isolates(tmp_path):
    path = tmp_path / "catalog.sqlite"
    scope = ("tenant", "repo", "trial", "version-a")
    rows = [{"type": "procedural", "tested": True, "title": "Check package export"}]
    catalog = LangGraphCatalog(path)
    assert catalog.read(scope) == [] and not path.exists()
    catalog.replace(scope, rows)
    code = (
        "import json,sys; from pathlib import Path; from harness.memory_langgraph import LangGraphCatalog; "
        "catalog=LangGraphCatalog(Path(sys.argv[1])); "
        "print(json.dumps(catalog.read(tuple(sys.argv[2:]))))"
    )
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run([sys.executable, "-c", code, str(path), *scope], cwd=root, check=True,
                            capture_output=True, text=True, timeout=15)
    assert json.loads(result.stdout) == rows
    assert catalog.read((*scope[:-1], "version-b")) == []
    assert catalog.read(scope[:-1]) == []


def test_replace_is_atomic_for_invalid_snapshots(tmp_path):
    catalog = LangGraphCatalog(tmp_path / "catalog.sqlite")
    scope = ("tenant", "repo", "trial")
    catalog.replace(scope, [{"id": "first"}])
    with pytest.raises(ValueError, match="snapshot"):
        catalog.replace(scope, [{"id": "too-many"}] * (MAX_RECORDS + 1))
    assert catalog.read(scope) == [{"id": "first"}]
    catalog.replace(scope, [{"id": "second"}])
    assert catalog.read(scope) == [{"id": "second"}]
    with pytest.raises(ValueError, match="namespace"):
        catalog.read(("tenant", "*"))


def test_digest_mismatch_does_not_return_corrupted_snapshot(tmp_path):
    db = tmp_path / "catalog.sqlite"
    LangGraphCatalog(db).replace(("repo",), [{"id": "first"}])
    with SqliteStore.from_conn_string(str(db)) as store:
        store.put(("harness-experience", "repo"), "controller-snapshot-v1",
                  {"records": [{"id": "alternate"}], "sha256": "wrong"}, index=False)
    with pytest.raises(ValueError, match="digest"):
        LangGraphCatalog(db).read(("repo",))
