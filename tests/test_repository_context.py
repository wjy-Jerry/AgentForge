from types import SimpleNamespace

from harness.context_budget import ContextItem, pack_context
from harness.repository_context import compact_map, compact_observation, memory_fits, relevant_memory, select_auto_memory


def test_compact_map_keeps_hit_and_static_dependency():
    modules = [{"path": "src/api.py", "imports": ["src/util.py"], "symbols": []},
               {"path": "src/util.py", "imports": [], "symbols": []},
               {"path": "src/unrelated.py", "imports": [], "symbols": []}]
    overview = {"commit_sha": "a" * 40, "files": 3, "top_level": {"src": 3}, "tests": [],
                "configs": [], "modules": modules, "test_entrypoint": None}
    selected = compact_map(overview, [{"path": "src/api.py"}])
    assert [row["path"] for row in selected["modules"]] == ["src/api.py", "src/util.py"]


def test_truncation_preserves_line_boundary_and_source_receipt():
    changed = compact_observation({"text": "def named():\n    return 0\n" + "x" * 80,
                                   "path": "src/api.py", "digest": "pinned", "start": 20,
                                   "end": 22, "lines": "20-22"}, text_limit=40)
    assert changed["text"] == "def named():\n    return 0"
    assert changed["truncated"] and changed["digest"] == "pinned"
    assert changed["end"] == 21 and changed["lines"] == "20-21"


def test_compact_map_preserves_highest_ranked_hit_under_module_limit():
    modules = [{"path": f"src/{i}.py", "imports": [], "symbols": []} for i in range(8)]
    overview = {"commit_sha": "a" * 40, "files": 8, "top_level": {}, "tests": [], "configs": [],
                "modules": modules, "test_entrypoint": None}
    result = compact_map(overview, list(reversed(modules)))
    assert [row["path"] for row in result["modules"]] == [f"src/{i}.py" for i in range(7, 0, -1)]


def test_memory_gate_requires_relevant_verified_procedure():
    good = SimpleNamespace(kind="procedural", verification="verified", topic="cross_file_api")
    episodic = SimpleNamespace(kind="episodic", verification="verified", topic="cross_file_api")
    unverified = SimpleNamespace(kind="procedural", verification="observed", topic="cross_file_api")
    assert relevant_memory([episodic, unverified, good], "Cross-file API change", "repository_plan") == [good]
    assert relevant_memory([good], "Repair string formatting", "repository_plan") == []
    assert relevant_memory([good], "Cross-file API change", "repository_edit") == []


def test_auto_memory_admits_one_success_per_matching_topic():
    cross = SimpleNamespace(kind="procedural", verification="verified", topic="cross_file_api", outcome="success")
    boundary = SimpleNamespace(kind="procedural", verification="verified", topic="validate_preconditions",
                               outcome="success")
    failed = SimpleNamespace(kind="procedural", verification="verified", topic="cross_file_api", outcome="failure")
    assert select_auto_memory([failed, cross, cross, boundary], "Cross-file API rejects eagerly") == [cross, boundary]
    assert select_auto_memory([cross, boundary], "Reject nonpositive sizes") == [boundary]
    assert select_auto_memory([cross, boundary], "Fix formatting") == []


def test_auto_memory_reserves_space_only_after_preserving_source_and_pinned_context():
    required = ContextItem("task", "retain this demand", pinned=True)
    source = ContextItem("source", "x" * 400)
    assert memory_fits(pack_context([required], 300))
    assert not memory_fits(pack_context([required], 200))
    assert not memory_fits(pack_context([required, source], 300))
