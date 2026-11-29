from decimal import Decimal
import subprocess
import sys
from time import monotonic
from types import SimpleNamespace

import httpx
import openai
import pytest
from pydantic import BaseModel

from app.config import Settings
from harness.contracts import RunRequest
from harness.model_gateway import MeteredAdapter, ModelBudgetExceeded, Pricing, ProviderLedger
from harness.persistence import RunStore
from harness.runtime import execute
from harness.sandbox import DockerExecutor, FixtureExecutor


class Reply(BaseModel):
    status: str


@pytest.mark.parametrize("chat", [False, True])
def test_model_adapter_wire_protocol_and_usage(chat):
    paths = []

    def transport(request):
        paths.append(request.url.path)
        assert b"fixture-model" in request.content
        if chat:
            payload = {"id": "chat-id", "model": "fixture-model", "object": "chat.completion", "created": 0,
                       "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant",
                                    "content": '{"status":"ok"}'}}],
                       "usage": {"prompt_tokens": 30, "completion_tokens": 5, "total_tokens": 35,
                                 "prompt_tokens_details": {"cached_tokens": 10}}}
        else:
            payload = {"id": "response-id", "model": "fixture-model", "object": "response", "created_at": 0,
                       "output": [{"id": "message-id", "type": "message", "role": "assistant", "status": "completed",
                                   "content": [{"type": "output_text", "annotations": [], "text": '{"status":"ok"}'}]}],
                       "usage": {"input_tokens": 30, "output_tokens": 5, "total_tokens": 35,
                                 "input_tokens_details": {"cached_tokens": 10},
                                 "output_tokens_details": {"reasoning_tokens": 0}}}
        return httpx.Response(200, json=payload)

    settings = Settings(openai_base_url="https://sandbox.invalid/v1" if chat else None,
                        design_model="fixture-model", llm_strict=True)
    model = MeteredAdapter(settings, 2, lambda *_: None)
    with openai.OpenAI(api_key="test-placeholder", base_url="https://sandbox.invalid/v1", max_retries=0,
                       http_client=httpx.Client(transport=httpx.MockTransport(transport))) as client:
        model._client = client
        answer = model.generate_json(system="Return status", user="Test", schema=Reply, metadata={"node_id": "design"})
    assert answer.status == "ok"
    assert paths == ["/v1/chat/completions" if chat else "/v1/responses"]
    assert model.usage()["cached_input_tokens"] == 10
    assert model.usage()["output_tokens"] == 5


def test_transient_retry_observes_attempt_and_token_budget(monkeypatch):
    monkeypatch.setattr("harness.model_gateway.time.sleep", lambda _: None)
    events = []
    ledger = ProviderLedger(2, lambda kind, data: events.append((kind, data)))
    attempt = 0

    def call(**_):
        nonlocal attempt
        attempt += 1
        if attempt == 1:
            raise openai.APIConnectionError(request=httpx.Request("POST", "https://sandbox.invalid"))
        return SimpleNamespace(usage=SimpleNamespace(input_tokens=9, output_tokens=2))

    ledger.invoke(call)
    assert attempt == 2 and ledger.usage()["missing_usage_calls"] == 1
    assert [data["ordinal"] for kind, data in events if kind == "model_call_started"] == [1, 2]
    with pytest.raises(ModelBudgetExceeded):
        ledger.invoke(call)
    capped = ProviderLedger(3, lambda *_: None, token_limit=5)
    capped.invoke(call)
    with pytest.raises(ModelBudgetExceeded, match="token"):
        capped.invoke(call)


def test_pricing_is_versioned_and_has_no_assumed_cached_rate():
    pricing = Pricing({"version": "unit", "models": {"ok": {"input": "2", "output": "8", "cached_input": "1"}}})
    usage = SimpleNamespace(input_tokens=20, output_tokens=5, input_tokens_details=SimpleNamespace(cached_tokens=10))
    ledger = ProviderLedger(3, lambda *_: None, pricing=pricing, cost_limit=Decimal("0.00006"))
    ledger.invoke(lambda **_: SimpleNamespace(model="ok", usage=usage), model="ok")
    assert Decimal(ledger.usage()["estimated_cost_usd"]) == Decimal("0.00007")
    assert ledger.usage()["pricing_versions"] == ["unit"]
    with pytest.raises(ModelBudgetExceeded, match="cost"):
        ledger.invoke(lambda **_: None, model="ok")
    assert pricing.cost({"model": "ok", "input_tokens": 20, "output_tokens": 5}) is None


def test_active_budget_excludes_approval_wait_and_keeps_crash_interval(monkeypatch, tmp_path):
    epoch = 100.0
    monkeypatch.setattr("harness.persistence.time.time", lambda: epoch)
    store = RunStore(tmp_path)
    run_id = store.create(RunRequest(task="records"))
    with store.workspace_claim(run_id) as (_, active, _):
        assert active == 0
        epoch = 104.0
        store.finish(run_id, {"waiting_approval": True})
    assert store.get(run_id)["active_seconds"] == 4
    epoch = 400.0
    assert store.resume(run_id, True)
    with store.workspace_claim(run_id) as (_, active, approved):
        assert active == 4 and approved
    epoch = 405.0
    with store.workspace_claim(run_id) as (_, active, _):
        assert active == 9


def test_expired_run_stops_before_model_setup(tmp_path):
    with pytest.raises(TimeoutError, match="before execution"):
        execute(RunRequest(task="records", mode="model"), tmp_path / "new", lambda *_: None,
                remaining_seconds=0)
    assert not (tmp_path / "new").exists()


def test_docker_command_uses_exact_probed_image(monkeypatch, tmp_path):
    expected = "sha256:" + "a" * 64
    seen = []

    def inspect(argv, **_):
        seen.append(argv)
        return subprocess.CompletedProcess(argv, 0, expected + "\n", "")

    monkeypatch.setattr("harness.sandbox.shutil.which", lambda executable: executable)
    monkeypatch.setattr("harness.sandbox.subprocess.run", inspect)
    executor = DockerExecutor()
    assert executor.probe() == expected
    assert executor.probe() == expected
    assert len(seen) == 1
    assert executor.command([sys.executable, "-c", "print(1)"], tmp_path, "test")[-4] == expected


def test_fixture_timeout_stops_descendant_holding_stdout(tmp_path):
    program = "import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(8)']); time.sleep(8)"
    launched = monotonic()
    result = FixtureExecutor()([sys.executable, "-c", program], tmp_path, 0.5)
    assert result.returncode == 124
    assert monotonic() - launched < 5.0
