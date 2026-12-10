from __future__ import annotations

import json
import os
import threading
import time
from decimal import Decimal, InvalidOperation
from pathlib import Path

from openai import APIConnectionError

from app.adapters.llm import LLMError
from app.adapters.openai_adapter import OpenAIAdapter
from harness.tracing import observe


class ModelBudgetExceeded(LLMError):
    def __init__(self, message: str, *, reason: str | None = None):
        super().__init__(message)
        self.reason = reason


class Pricing:
    """Operator-provided USD per million token rates, keyed by provider model ID."""

    def __init__(self, catalog: dict):
        try:
            self.version = catalog["version"]
            if not isinstance(self.version, str) or not self.version or len(self.version) > 80:
                raise ValueError
            self.rates = {}
            for model, row in catalog["models"].items():
                prices = {kind: Decimal(str(value)) for kind, value in row.items()}
                if set(prices) - {"input", "cached_input", "output"} or not {"input", "output"} <= set(prices):
                    raise ValueError
                if any(not rate.is_finite() or rate < 0 for rate in prices.values()):
                    raise ValueError
                self.rates[model] = prices
        except (AttributeError, KeyError, TypeError, InvalidOperation, ValueError) as exc:
            raise ValueError("Invalid pricing catalog. Provide a version and model input/output rates.") from exc

    @classmethod
    def configured(cls):
        name = os.getenv("HARNESS_PRICING_FILE")
        if not name:
            return None
        path = Path(name)
        if path.stat().st_size > 128_000:
            raise ValueError("Pricing catalog is too large.")
        return cls(json.loads(path.read_text(encoding="utf-8-sig")))

    def cost(self, record: dict) -> Decimal | None:
        model = record.get("response_model") or record.get("model")
        rates = self.rates.get(model)
        if rates is None:
            return None
        input_tokens, output_tokens = record.get("input_tokens"), record.get("output_tokens")
        cached = record.get("cached_input_tokens")
        if input_tokens is None or output_tokens is None:
            return None
        if "cached_input" in rates:
            if cached is None:
                return None
            input_charge = (input_tokens - cached) * rates["input"] + cached * rates["cached_input"]
        else:
            input_charge = input_tokens * rates["input"]
        return (input_charge + output_tokens * rates["output"]) / 1_000_000


def _token(record, field):
    value = getattr(record, field, None)
    return value if type(value) is int and value >= 0 else None


def _transient(error: Exception) -> bool:
    status = getattr(error, "status_code", None)
    return isinstance(error, APIConnectionError) or status in (408, 429, 500, 502, 503, 504)


class ProviderLedger:
    def __init__(self, limit: int, emit, deadline: float | None = None, history=(), *,
                 pricing: Pricing | None = None, token_limit: int | None = None,
                 cost_limit: Decimal | None = None, retries: int = 1):
        self.limit = limit
        self.emit = emit
        self.calls: list[dict] = [dict(call) for call in history]
        self.deadline = deadline
        self.pricing = pricing if pricing is not None else Pricing.configured()
        self.token_limit = token_limit
        self.cost_limit = cost_limit
        self.retries = retries
        self.global_budget = None
        self.global_run_id = None
        self._lock = threading.Lock()
        if cost_limit is not None and self.pricing is None:
            raise ValueError("A model cost limit needs HARNESS_PRICING_FILE.")

    def _reserve(self, request, retry: int):
        model = request.get("model")
        ticket = None
        with self._lock:
            if len(self.calls) >= self.limit:
                raise ModelBudgetExceeded("Model call budget exhausted.", reason="run_call_limit")
            if self.token_limit is not None:
                tokens = 0
                for call in self.calls:
                    if call.get("input_tokens") is None or call.get("output_tokens") is None:
                        raise ModelBudgetExceeded("Token budget cannot admit calls with prior unknown usage.",
                                                  reason="run_token_usage_unknown")
                    tokens += call["input_tokens"] + call["output_tokens"]
                if tokens >= self.token_limit:
                    raise ModelBudgetExceeded("Model token budget exhausted.", reason="run_token_limit")
            if self.cost_limit is not None:
                if model not in self.pricing.rates:
                    raise ModelBudgetExceeded("Requested model has no configured rate.")
                amount = Decimal(0)
                for call in self.calls:
                    charge = call.get("estimated_cost_usd")
                    if charge is None:
                        raise ModelBudgetExceeded("Cost budget cannot admit calls with prior unknown charges.")
                    amount += Decimal(charge)
                if amount >= self.cost_limit:
                    raise ModelBudgetExceeded("Model cost budget exhausted.")
            record = {"model": model, "ordinal": len(self.calls) + 1}
            if retry:
                record["retry"] = retry
            if self.global_budget is not None:
                ticket, request = self.global_budget.reserve(
                    request, run_id=self.global_run_id, run_token_limit=self.token_limit,
                )
                record["global_reservation_id"] = ticket
            self.calls.append(record)
        try:
            self.emit("model_call_started", record.copy())
        except BaseException:
            if ticket is not None:
                self.global_budget.unsent(ticket)
            raise
        return record, request, ticket

    def invoke(self, method, *, span=None, **kwargs):
        for retry in range(self.retries + 1):
            started = time.perf_counter()
            if self.deadline is not None:
                remaining = self.deadline - started
                if remaining <= 0:
                    raise TimeoutError("Run time budget exhausted.")
                kwargs["timeout"] = min(60.0, remaining)
            try:
                record, request, ticket = self._reserve(kwargs, retry)
            except ModelBudgetExceeded as error:
                if self.global_budget is not None:
                    self.emit("provider_budget_denied", {
                        "reason": error.reason or "run_budget_limit", "next_ordinal": len(self.calls) + 1,
                        **getattr(error, "reservation", {}),
                    })
                raise
            if ticket is not None and self.deadline is not None:
                remaining = self.deadline - time.perf_counter()
                if remaining <= 0:
                    self.global_budget.unsent(ticket)
                    raise TimeoutError("Run time budget exhausted before model dispatch.")
                request["timeout"] = min(60.0, remaining)
            call_error = None
            try:
                response = method(**request)
                usage = getattr(response, "usage", None)
                details = getattr(usage, "input_tokens_details", None) or getattr(usage, "prompt_tokens_details", None)
                cached = _token(details, "cached_tokens")
                input_tokens = _token(usage, "input_tokens")
                output_tokens = _token(usage, "output_tokens")
                input_tokens = input_tokens if input_tokens is not None else _token(usage, "prompt_tokens")
                output_tokens = output_tokens if output_tokens is not None else _token(usage, "completion_tokens")
                record.update(response_model=getattr(response, "model", None), input_tokens=input_tokens,
                              output_tokens=output_tokens,
                              cached_input_tokens=cached if cached is not None and input_tokens is not None
                              and cached <= input_tokens else None)
                if ticket is not None and (reported_total := _token(usage, "total_tokens")) is not None:
                    record["provider_total_tokens"] = reported_total
                if self.pricing is not None:
                    charge = self.pricing.cost(record)
                    record["pricing_version"] = self.pricing.version
                    record["estimated_cost_usd"] = str(charge) if charge is not None else None
                return response
            except BaseException as error:
                call_error = error
                record["error_class"] = type(error).__name__
                if not isinstance(error, Exception) or retry >= self.retries or not _transient(error):
                    raise
            finally:
                record["duration_ms"] = round((time.perf_counter() - started) * 1000)
                if span is not None:
                    for source, target in (('model', 'gen_ai.request.model'),
                                           ('response_model', 'gen_ai.response.model'),
                                           ('input_tokens', 'gen_ai.usage.input_tokens'),
                                           ('output_tokens', 'gen_ai.usage.output_tokens'),
                                           ('cached_input_tokens', 'gen_ai.usage.cache_read.input_tokens'),
                                           ('estimated_cost_usd', 'agentforge.estimated_cost_usd')):
                        if (value := record.get(source)) is not None:
                            span.set_attribute(target, value)
                    span.set_attribute('agentforge.model_attempt', record['ordinal'])
                if ticket is not None:
                    self.global_budget.finish(ticket, record, call_error)
                self.emit("model_call", record.copy())
            delay = 0.25 * (2 ** retry)
            if self.deadline is not None and time.perf_counter() + delay >= self.deadline:
                raise TimeoutError("No execution budget remains for a model retry.")
            time.sleep(delay)
        raise AssertionError("Provider retry loop exhausted")

    def usage(self):
        if not self.calls:
            return None

        def total(field: str):
            values = [call.get(field) for call in self.calls]
            return sum(values) if all(isinstance(value, int) for value in values) else None

        summary = {
            "calls": len(self.calls),
            "input_tokens": total("input_tokens"),
            "output_tokens": total("output_tokens"),
            "cached_input_tokens": total("cached_input_tokens"),
            "missing_usage_calls": sum(call.get("input_tokens") is None or call.get("output_tokens") is None
                                       for call in self.calls),
        }
        if self.pricing is not None:
            charges = [call.get("estimated_cost_usd") for call in self.calls]
            versions = sorted({call["pricing_version"] for call in self.calls if call.get("pricing_version")})
            summary.update(estimated_cost_usd=str(sum(Decimal(charge) for charge in charges))
                           if all(charge is not None for charge in charges) else None, pricing_versions=versions)
        return summary


class MeteredAdapter(OpenAIAdapter):
    def __init__(self, settings, limit: int, emit, deadline: float | None = None, history=(), *,
                 token_limit: int | None = None, cost_limit: Decimal | None = None):
        super().__init__(settings=settings)
        if self.available:
            self._client = self._client.with_options(max_retries=0)
        self.ledger = ProviderLedger(limit, emit, deadline, history, token_limit=token_limit, cost_limit=cost_limit)

    def _request(self, method, **kwargs):
        with observe('agentforge.gateway.request') as span:
            return self.ledger.invoke(method, span=span, **kwargs)

    def native_function_model(self, model: str, *, multiple_tools=False):
        """Use the existing provider ledger for non-streaming native function turns."""
        from harness.function_model import FunctionModel

        configured = (self.settings.design_model, self.settings.code_model, self.settings.test_model)
        if not self.available or not model or model not in configured or self.ledger.retries:
            raise ValueError('Native tool transport requires a configured model and a no-retry provider ledger.')

        def send(payload, timeout):
            def create(**request):
                request['timeout'] = min(timeout, request.get('timeout', timeout))
                return self._client.chat.completions.create(**request)

            response = self._request(create, **payload, timeout=timeout)
            return response.model_dump()

        return FunctionModel(model, send, multiple_tools=multiple_tools)

    def user_content_allowance(self, system, schema, metadata):
        budget = self.ledger.global_budget
        if budget is None or not self._use_chat_completions:
            return None
        code_limit = self.settings.code_max_output_tokens if metadata.get("node_id") == "code" else None
        empty_request = self._chat_json_request(self._model_for(metadata), system, "", schema, code_limit)
        return budget.user_content_allowance(empty_request, run_id=self.ledger.global_run_id,
                                             run_token_limit=self.ledger.token_limit)

    def _validation_error_summary(self, exc):
        if self.ledger.global_budget is not None:
            self.ledger.emit("model_response_invalid", {
                "error_class": type(exc).__name__, "ordinal": len(self.ledger.calls),
            })
        return super()._validation_error_summary(exc)

    def usage(self):
        return self.ledger.usage()
