import json

from fastapi.testclient import TestClient

from harness.api import create_app
from harness.repository_profiles import RepositoryRunStore, load_profiles


_BASE = "/api/v1/repository-runs"
_TOKEN = "fixture-operator-token"
_AUTH = {"Authorization": f"Bearer {_TOKEN}"}


def _setup(tmp_path, monkeypatch):
    root = tmp_path / "runtime"
    profiles = tmp_path / "profiles.json"
    profiles.write_text(json.dumps({
        "task-one": {
            "commit": "a" * 40, "source": "operator-source", "hidden": "operator-acceptance",
            "issue": "Extend supported date formatting.", "write_roots": ["src"], "allow_model": True,
        }
    }), encoding="utf-8")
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
