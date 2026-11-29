import pytest
from fastapi.testclient import TestClient

import app.api.main as legacy
from app.agents.code_agent import CodeAgent


def test_legacy_upload_is_bounded_and_paused_batches_do_not_publish(engine, monkeypatch):
    monkeypatch.setattr(legacy, "store", engine.store)
    monkeypatch.setattr(legacy, "orchestrator", engine)
    with TestClient(legacy.app) as client:
        response = client.post("/api/v1/batches",
                               files={"file": ("large.md", b"x" * (1024 * 1024 + 1), "text/markdown")})
        assert response.status_code == 413
        state = engine.create_batch_from_bytes(filename="tasks.md", content=b"# Task tracker", mode="manual")
        app = engine.store.output_batch_dir(state.batch_id) / "src" / "api.py"
        app.parent.mkdir()
        app.write_text("# draft", encoding="utf-8")
        state.status = "paused"
        engine.store.save_state(state)
        assert client.get(f"/api/v1/batches/{state.batch_id}/package").status_code == 404


def test_batch_state_must_match_requested_identifier(engine):
    state = engine.create_batch_from_bytes(filename="tasks.md", content=b"# Task tracker")
    engine.store.write_json(engine.store.status_path("another"), state.model_dump(mode="json"))
    with pytest.raises(ValueError, match="identifier"):
        engine.store.load_state("another")


def test_generated_readme_uses_platform_launch_command(engine):
    agent = CodeAgent(store=engine.store, llm=engine.llm)
    readme = agent._readme("sample", {"run_instructions": ["python -V"], "frontend_root": "frontend"})
    assert "python -m uvicorn src.api:app --host 127.0.0.1 --port 8001" in readme
    assert "python -V" not in readme
