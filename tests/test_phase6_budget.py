from types import SimpleNamespace

import httpx
import openai
import pytest
from pydantic import BaseModel

from app.config import Settings
from evaluation.phase6_budget import ExperimentBudgetExceeded, ProviderBudget
from harness.model_gateway import MeteredAdapter, ProviderLedger


def ledger(budget, run_id, *, emit=lambda *_: None, local_tokens=None, retries=0):
    meter = ProviderLedger(10, emit, token_limit=local_tokens, retries=retries)
    meter.global_budget = budget
    meter.global_run_id = run_id
    return meter


def request(text="task"):
    return {"model": "fixture", "messages": [{"role": "user", "content": text}]}


def used(received, **kwargs):
    received.append(kwargs)
    return SimpleNamespace(usage=SimpleNamespace(input_tokens=10, output_tokens=7))


def test_budget_crosses_model_ledgers_and_survives_restart(tmp_path):
    path = tmp_path / "budget.sqlite"
    budget = ProviderBudget(path, max_calls=2, max_tokens=5000, max_output_tokens=64)
    received = []
    ledger(budget, "first").invoke(lambda **kw: used(received, **kw), **request("never-persist-task"))
    reloaded = ProviderBudget(path, max_calls=2, max_tokens=5000, max_output_tokens=64)
    ledger(reloaded, "second").invoke(lambda **kw: used(received, **kw), input="task", model="fixture")
    events = []
    with pytest.raises(ExperimentBudgetExceeded, match="global_call_limit"):
        ledger(reloaded, "third", emit=lambda kind, data: events.append((kind, data))).invoke(
            lambda **kw: used(received, **kw), **request(),
        )
    assert events == [("provider_budget_denied", {"reason": "global_call_limit", "next_ordinal": 1})]
    assert received[0]["max_tokens"] == received[1]["max_output_tokens"] == 64
    assert reloaded.summary()["charged_tokens"] == 34
    assert reloaded.summary()["stop_reason"] == "global_call_limit"
    assert [row["run_id"] for row in reloaded.records()] == ["first", "second"]
    assert b"never-persist-task" not in path.read_bytes()
    with pytest.raises(ValueError, match="different"):
        ProviderBudget(path, max_calls=3, max_tokens=5000, max_output_tokens=64)


@pytest.mark.parametrize(("total", "local", "reason"), [
    (800, None, "global_token_limit"),
    (5000, 800, "run_token_limit"),
])
def test_reserves_input_and_output_before_provider_dispatch(tmp_path, total, local, reason):
    budget = ProviderBudget(tmp_path / "budget.sqlite", max_tokens=total, max_output_tokens=64)
    received, events = [], []
    with pytest.raises(ExperimentBudgetExceeded, match=reason):
        ledger(budget, "first", local_tokens=local, emit=lambda *event: events.append(event)).invoke(
            lambda **kw: used(received, **kw), **request("汉" * 150))
    assert not received and budget.summary()["requests_attempted"] == 0
    kind, diagnostic = events[-1]
    assert kind == "provider_budget_denied" and diagnostic["reason"] == reason
    assert diagnostic["remaining_tokens"] == 800 and diagnostic["output_bound"] == 64
    assert diagnostic["input_bound"] + diagnostic["output_bound"] > diagnostic["remaining_tokens"]


def test_advisory_space_counts_json_escape_bytes_and_preserves_authoritative_reservation(tmp_path):
    import json

    budget = ProviderBudget(tmp_path / "budget.sqlite", max_tokens=3000, max_output_tokens=64)
    content = 'A\\B\n"汉"'
    encoded = len(json.dumps(content, ensure_ascii=False).encode()) - 2
    _, baseline, output = budget._prepare(request(""))
    cap = baseline + output + encoded
    assert budget.user_content_allowance(request(""), run_id="first", run_token_limit=cap) == encoded
    with pytest.raises(ExperimentBudgetExceeded):
        budget.reserve(request(content + "!"), run_id="first", run_token_limit=cap)
    ticket, sent = budget.reserve(request(content), run_id="first", run_token_limit=cap)
    assert sent["max_tokens"] == output
    assert budget.records()[0]["id"] == ticket and budget.records()[0]["charge"] == cap


def test_uncertain_usage_keeps_charge_and_report_distinguishes_unknown_from_zero(tmp_path):
    budget = ProviderBudget(tmp_path / "budget.sqlite", max_tokens=1000, max_output_tokens=64)
    ledger(budget, "first").invoke(lambda **_: SimpleNamespace(), **request())
    info = budget.summary()
    assert info["input_tokens"] is info["output_tokens"] is None
    assert info["unknown_usage_calls"] == 1
    row = budget.records()[0]
    assert info["charged_tokens"] == row["input_bound"] + row["output_bound"]
    with pytest.raises(ExperimentBudgetExceeded, match="global_token_limit"):
        ledger(budget, "another").invoke(lambda **_: None, **request())


def test_an_inflight_call_disallows_another_then_recovers_without_returning_tokens(tmp_path):
    budget = ProviderBudget(tmp_path / "budget.sqlite", max_tokens=3000, max_output_tokens=64)
    _, capped = budget.reserve({**request(), "max_tokens": 10}, run_id="first")
    assert capped["max_tokens"] == 10
    with pytest.raises(ExperimentBudgetExceeded, match="provider_call_in_flight_or_interrupted"):
        budget.reserve(request(), run_id="second")
    pending = budget.summary()
    assert pending["pending_requests"] == 1
    assert budget.recover_interrupted() == 1
    summary = budget.summary()
    assert summary["pending_requests"] == 0
    assert summary["charged_tokens"] == pending["charged_tokens"]
    assert budget.records()[0]["outcome"] == "interrupted"
    assert budget.reserve(request(), run_id="next")[0] == 2


@pytest.mark.parametrize(("status", "reason"), [
    (429, "provider_rate_limited"), (402, "provider_auth_or_quota"), (503, "provider_unavailable"),
])
def test_provider_outage_persists_and_never_retries_network(tmp_path, monkeypatch, status, reason):
    monkeypatch.setattr("harness.model_gateway.time.sleep", lambda _: None)
    path = tmp_path / "budget.sqlite"
    budget = ProviderBudget(path)
    received = []

    def call(**kw):
        received.append(kw)
        error = RuntimeError("body should not be persisted")
        error.status_code = status
        raise error

    with pytest.raises((RuntimeError, ExperimentBudgetExceeded)):
        ledger(budget, "first", retries=2).invoke(call, **request())
    assert ProviderBudget(path).summary()["stop_reason"] == reason
    with pytest.raises(ExperimentBudgetExceeded, match=reason):
        ledger(budget, "second").invoke(call, **request())
    assert len(received) == 1
    assert budget.records()[0]["provider_status"] == status
    assert b"body should not be persisted" not in path.read_bytes()


def test_unemitted_request_is_not_dispatched_and_releases_reservation(tmp_path):
    budget = ProviderBudget(tmp_path / "budget.sqlite", max_calls=1)

    def emit(*_):
        raise InterruptedError

    with pytest.raises(InterruptedError):
        ledger(budget, "unsent", emit=emit).invoke(lambda **_: pytest.fail("called"), **request())
    assert budget.summary()["requests_attempted"] == budget.summary()["charged_tokens"] == 0
    assert budget.records()[0]["outcome"] == "unsent"


def test_underestimated_provider_usage_is_recorded_and_stops_future_calls(tmp_path):
    budget = ProviderBudget(tmp_path / "budget.sqlite", max_tokens=1500, max_output_tokens=32)
    ledger(budget, "first").invoke(
        lambda **_: SimpleNamespace(usage=SimpleNamespace(input_tokens=20, output_tokens=45)), **request(),
    )
    assert budget.summary()["charged_tokens"] == 65
    assert budget.summary()["stop_reason"] == "provider_exceeded_reservation"
    with pytest.raises(ExperimentBudgetExceeded, match="provider_exceeded_reservation"):
        budget.reserve(request(), run_id="second")


def test_chat_schema_correction_uses_reserved_budget_and_traces_invalid_response(tmp_path):
    class Reply(BaseModel):
        status: str

    requests, events = [], []

    def transport(incoming):
        request_body = incoming.read()
        requests.append(request_body)
        text = '{"wrong":"assert schema"}' if len(requests) == 1 else '{"status":"ok"}'
        return httpx.Response(200, json={
            "id": "mock-response", "object": "chat.completion", "created": 1, "model": "fixture",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 4, "total_tokens": 16},
        })

    budget = ProviderBudget(tmp_path / "budget.sqlite", max_calls=2, max_output_tokens=128)
    settings = Settings(openai_base_url="https://sandbox.invalid/v1", design_model="fixture", llm_strict=True)
    model = MeteredAdapter(settings, 2, lambda kind, row: events.append((kind, row)))
    model.ledger.global_budget = budget
    model.ledger.global_run_id = "schema-correction"
    with openai.OpenAI(base_url="https://sandbox.invalid/v1", api_key="local-test",
                       http_client=httpx.Client(transport=httpx.MockTransport(transport))) as model._client:
        assert model.generate_json(system="Return a status", user="fixture", schema=Reply).status == "ok"
    assert len(requests) == 2 and b'"max_tokens":128' in requests[0]
    assert [row["ordinal"] for kind, row in events if kind == "model_response_invalid"] == [1]
    first, second = budget.records()
    assert second["input_bound"] > first["input_bound"]
    assert budget.summary()["charged_tokens"] == 32
