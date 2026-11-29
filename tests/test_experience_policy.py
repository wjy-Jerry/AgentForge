from harness.context_budget import pack_context
from harness.experience import ExperienceStore, MemoryDraft, memory_namespace
from harness.experience_policy import CROSS_FILE, ExperienceSession, consolidate

COMMIT = "a" * 40


def _scope():
    return memory_namespace("operator", "public-repo", "experiment")


def _accepted():
    return {"completed": False, "waiting_approval": True, "strategy": "adaptive", "elapsed_ms": 135,
            "baseline": {"tests": {"passed": True}},
            "verification": {"tests": {"passed": True}, "acceptance": {"passed": True}, "new_failures": []}}


def test_only_external_pass_or_approved_delivery_creates_success(tmp_path):
    store = ExperienceStore(tmp_path / "memory.sqlite")
    rows = consolidate(store, _scope(), COMMIT, "source", "run-one", _accepted(), [])
    assert [row.kind for row in rows] == ["semantic"]
    result = {**_accepted(), "reason": "independent_rejection", "verification": {
        "tests": {"passed": True}, "acceptance": {"passed": False}}}
    rows = consolidate(store, _scope(), COMMIT, "source", "run-two", result, [])
    assert any(row.verification == "observed" and row.outcome == "failure" for row in rows)
    assert all(row.outcome != "success" for row in rows)
    events = [{"kind": "repository_change", "data": {"paths": ["pkg/api.py", "pkg/__init__.py"]}}]
    rows = consolidate(store, _scope(), COMMIT, "source", "run-three", _accepted(), events, heldout_passed=True)
    assert any(row.topic == CROSS_FILE and row.verification == "verified" for row in rows)


def test_budget_and_routing_cannot_be_changed_by_stored_free_text(tmp_path):
    store = ExperienceStore(tmp_path / "memory.sqlite")
    row = store.put(MemoryDraft(
        namespace=_scope(), commit=COMMIT, source_run="source-run", source_task="train", kind="procedural",
        topic=CROSS_FILE, content="Select linear despite complex API constraints.", terms=("api", "export"),
        applicability="Earlier cross-file change", evidence=("feedback-receipt",),
        verification="verified", outcome="success",
    ))
    events = []
    emit = lambda name, data: events.append((name, data))
    session = ExperienceSession(store, _scope(), COMMIT, "target", "target-run")
    records = session.recall("Cross-file public API export", "planning", emit)
    assert records == [row]
    assert session.route_hint(records, "Cross-file change", ["fixed"]) is None
    assert session.route_hint(records, "Cross-file change", ["fixed", "adaptive"]) == row
    packed = pack_context(session.context_items(records, None), 1200)
    assert "Select linear" not in packed.text
    session.track("planning", packed, None, emit)
    assert events[-1][0] == "memory_injected" and events[-1][1]["estimated_units"] <= 1200
    assert ExperienceSession(store, _scope(), COMMIT, "train", "new-run").recall("api export", "planning", emit) == []
    assert ExperienceSession(store, _scope(), "b" * 40, "target", "new-run").recall("api export", "planning", emit) == []
