import json

from fastapi.testclient import TestClient

from evaluation.phase6_store import ExperimentStore
from harness.api import create_app
from harness.experience import ExperienceStore, MemoryDraft, memory_namespace
from harness.repository_profiles import RepositoryRunStore, load_profiles


_BASE = "/api/v1/repository-runs"
_TOKEN = "fixture-operator-token"
_AUTH = {"Authorization": f"Bearer {_TOKEN}"}


def _setup(tmp_path, monkeypatch, *, memory_profiles=None):
    root = tmp_path / "runtime"
    profiles = tmp_path / "profiles.json"
    settings = {
        "task-one": {
            "commit": "a" * 40, "source": "operator-source", "hidden": "operator-acceptance",
            "issue": "Extend supported date formatting.", "write_roots": ["src"], "allow_model": True,
        }
    }
    for key, namespace in (memory_profiles or {}).items():
        settings[key] = settings["task-one"] | {"memory_namespace": namespace}
    profiles.write_text(json.dumps(settings), encoding="utf-8")
    monkeypatch.setenv("HARNESS_REPOSITORY_PROFILES", str(profiles))
    monkeypatch.setenv("HARNESS_REPOSITORY_API_TOKEN", _TOKEN)
    return TestClient(create_app(root)), RepositoryRunStore(root / "repository")


def test_repository_api_disabled_by_default(tmp_path, monkeypatch):
    monkeypatch.delenv("HARNESS_REPOSITORY_API_TOKEN", raising=False)
    monkeypatch.delenv("HARNESS_REPOSITORY_PROFILES", raising=False)
    with TestClient(create_app(tmp_path)) as client:
        assert client.get(_BASE).status_code == 404
        assert client.get("/api/v1/runs").json() == []


def test_repository_api_resolves_only_operator_owned_profile(tmp_path, monkeypatch):
    client, store = _setup(tmp_path, monkeypatch)
    with client:
        assert client.get(_BASE).status_code == 401
        assert client.get("/api/v1/repository-profiles", headers={"Authorization": "Bearer incorrect"}).status_code == 401
        profiles = client.get("/api/v1/repository-profiles", headers=_AUTH)
        assert profiles.headers["cache-control"] == "no-store"
        assert profiles.json() == [{
            "id": "task-one", "commit": "a" * 40, "issue": "Extend supported date formatting.",
            "require_approval": True,
        }]
        assert "operator-source" not in profiles.text and "operator-acceptance" not in profiles.text
        assert client.post(_BASE, headers=_AUTH, json={"profile": "missing"}).status_code == 404
        for field, value in (("source", "/other/repo"), ("hidden", "private"), ("require_approval", False)):
            response = client.post(_BASE, headers=_AUTH, json={"profile": "task-one", field: value})
            assert response.status_code == 422

        headers = {**_AUTH, "Idempotency-Key": "repo-api-submit"}
        post = {"profile": "task-one", "issue": "Extend date formatting.", "engine": "auto"}
        created = client.post(_BASE, headers=headers, json=post)
        assert created.status_code == 202
        assert client.post(_BASE, headers=headers, json=post).json() == created.json()
        assert client.post(_BASE, headers=headers, json=post | {"issue": "Different task."}).status_code == 409
        run_id = created.json()["id"]
        assert run_id in store.pending()
        assert client.get("/api/v1/runs").json() == []
        request = store.get(run_id)["request"]
        assert request["require_approval"] is True
        assert request["profile_revision"] == load_profiles()["task-one"].revision()
        events = client.get(f"{_BASE}/{run_id}/events", headers=_AUTH).json()
        assert [entry["kind"] for entry in events] == ["queued"]
        assert client.get(f"{_BASE}/{run_id}/events?after={events[0]['seq']}", headers=_AUTH).json() == []


def test_repository_patch_is_previewed_and_published_in_distinct_states(tmp_path, monkeypatch):
    client, store = _setup(tmp_path, monkeypatch)
    with client:
        accepted = client.post(_BASE, headers=_AUTH, json={"profile": "task-one"})
        run_id = accepted.json()["id"]
        base = f"{_BASE}/{run_id}"
        with store.workspace_claim(run_id) as claim:
            assert claim is not None
            workspace = store.root / run_id
            (workspace / "draft.patch").write_bytes(b"diff --git a/core.py b/core.py\n")
            # A stray published filename cannot bypass the pause.
            (workspace / "change.patch").write_bytes(b"stray")
            store.finish(run_id, {"completed": False, "waiting_approval": True})
        assert client.get(f"{base}/preview").status_code == 401
        assert client.get(f"{base}/patch", headers=_AUTH).status_code == 404
        preview = client.get(f"{base}/preview", headers=_AUTH)
        assert preview.text == "diff --git a/core.py b/core.py\n"
        assert preview.headers["cache-control"] == "no-store"
        assert client.post(f"{base}/approve", headers=_AUTH, json={"approved": True}).status_code == 202
        assert client.get(f"{base}/preview", headers=_AUTH).status_code == 404
        with store.workspace_claim(run_id) as claim:
            assert claim[2] is True
            (workspace / "change.patch").write_bytes(b"approved")
            store.finish(run_id, {"completed": True, "artifact": "change.patch"})
        final = client.get(f"{base}/patch", headers=_AUTH)
        assert final.content == b"approved"
        assert "attachment" in final.headers["content-disposition"]
        (workspace / "change.patch").write_bytes(b"x" * 1_048_577)
        assert client.get(f"{base}/patch", headers=_AUTH).status_code == 404


def _draft(namespace, topic, kind):
    return MemoryDraft(namespace=namespace, commit="a" * 40, source_run="evidence-1", source_task="format-date",
                       kind=kind, topic=topic, content="The date formatter preserves the expected date.",
                       terms=("date", "formatter"), evidence=("public-test:passed",), verification="verified",
                       outcome="knowledge", applicability="Date formatting work.")


def test_repository_memory_uses_operator_profile_scope(tmp_path, monkeypatch):
    first = memory_namespace("tenant", "first")
    second = memory_namespace("tenant", "second")
    client, runs = _setup(tmp_path, monkeypatch, memory_profiles={"first": first, "second": second})
    store = ExperienceStore(tmp_path / "runtime" / "experience.sqlite3")
    semantic = store.put(_draft(first, "date-formatting", "semantic"))
    episodic = store.put(_draft(first, "format-retrospective", "episodic"))
    other = store.put(_draft(second, "private-date-formatting", "semantic"))
    base = "/api/v1/repository-profiles"
    path = f"{base}/first/memory"
    with client:
        assert client.get(path).status_code == 401
        assert client.delete(f"{path}/{semantic.id}").status_code == 401
        assert client.get(f"{base}/task-one/memory", headers=_AUTH).status_code == 404
        response = client.get(path, params={"kind": "semantic"}, headers=_AUTH)
        records = response.json()
        assert response.headers["cache-control"] == "no-store"
        assert [item["id"] for item in records] == [semantic.id]
        assert records[0]["verification"] == "verified" and records[0]["source_run"] == "evidence-1"
        assert not ({"namespace", "terms"} & records[0].keys())
        assert client.delete(f"{path}/{other.id}", headers=_AUTH).status_code == 404
        assert client.post(f"{path}/{other.id}/invalidate", headers=_AUTH).status_code == 404
        assert [item.id for item in store.list(second)] == [other.id]

        assert client.post(f"{path}/{semantic.id}/invalidate", headers=_AUTH).status_code == 204
        assert [item["id"] for item in client.get(path, headers=_AUTH).json()] == [episodic.id]
        inactive = client.get(path, params={"kind": "semantic", "include_inactive": True}, headers=_AUTH)
        assert inactive.json()[0]["active"] is False
        assert client.delete(f"{path}/{semantic.id}", headers=_AUTH).status_code == 204
        assert client.get(path, params={"kind": "semantic", "include_inactive": True}, headers=_AUTH).json() == []

        assert client.post(_BASE, headers=_AUTH, json={"profile": "task-one", "memory_enabled": True}).status_code == 422
        assert client.post(_BASE, headers=_AUTH, json={"profile": "first", "memory_namespace": second}).status_code == 422
        created = client.post(_BASE, headers=_AUTH, json={"profile": "first", "memory_enabled": True})
        assert created.status_code == 202
        assert runs.get(created.json()["id"])["request"]["memory_enabled"] is True


def test_memory_comparison_publishes_measured_aggregates_without_run_contents(tmp_path, monkeypatch):
    with ExperimentStore(tmp_path / "experiment", {"seed": 613}) as store:
        for arm, completed, usage in (
            ("memory_off", True, {"calls": 2, "input_tokens": 10, "output_tokens": 4}),
            ("memory_fts5", False, {"calls": 3, "input_tokens": None, "output_tokens": 3}),
            ("unrelated", True, {"calls": 6, "input_tokens": 70, "output_tokens": 20}),
        ):
            run = store.begin({"arm": arm, "task_id": "private-case-identifier", "study": "memory",
                               "mode": "model", "split": "holdout", "repeat": 1})
            store.finish(run, {"completed": completed, "model_usage": usage, "elapsed_ms": 55})
        store.export()
    monkeypatch.setenv("HARNESS_REPOSITORY_MEMORY_SUMMARY", str(tmp_path / "experiment" / "summary.json"))
    client, _ = _setup(tmp_path, monkeypatch)
    path = "/api/v1/repository-memory-results"
    with client:
        assert client.get(path).status_code == 401
        verified = client.get(path, headers=_AUTH)
        assert verified.status_code == 200 and "private-case-identifier" not in verified.text
        assert verified.json() == [
            {"arm": "memory_fts5", "mode": "model", "split": "holdout", "passed": 0, "attempts": 1,
             "model_calls": 3, "input_tokens": None, "output_tokens": 3, "wall_median_ms": 55},
            {"arm": "memory_off", "mode": "model", "split": "holdout", "passed": 1, "attempts": 1,
             "model_calls": 2, "input_tokens": 10, "output_tokens": 4, "wall_median_ms": 55},
        ]
