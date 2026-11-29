from __future__ import annotations

import time

from app.adapters.llm import LLMError
from app.adapters.openai_adapter import OpenAIAdapter


class ProviderLedger:
    def __init__(self, limit: int, emit, deadline: float | None = None, history=()):
        self.limit = limit
        self.emit = emit
        self.calls: list[dict] = list(history)
        self.deadline = deadline

    def invoke(self, method, **kwargs):
        if len(self.calls) >= self.limit:
            raise LLMError("Model call budget exhausted.")
        started = time.perf_counter()
        if self.deadline is not None:
            remaining = self.deadline - started
            if remaining <= 0:
                raise TimeoutError("Run time budget exhausted.")
            kwargs["timeout"] = min(60.0, remaining)
        record = {"model": kwargs.get("model"), "ordinal": len(self.calls) + 1}
        self.calls.append(record)
        self.emit("model_call_started", record.copy())
        try:
            response = method(**kwargs)
            usage = getattr(response, "usage", None)
            prompt_details = getattr(usage, "input_tokens_details", None) or getattr(usage, "prompt_tokens_details", None)
            record.update(
                response_model=getattr(response, "model", None),
                input_tokens=getattr(usage, "input_tokens", getattr(usage, "prompt_tokens", None)),
                output_tokens=getattr(usage, "output_tokens", getattr(usage, "completion_tokens", None)),
                cached_input_tokens=getattr(prompt_details, "cached_tokens", None),
            )
            return response
        except Exception as exc:
            record["error_class"] = type(exc).__name__
            raise
        finally:
            record["duration_ms"] = round((time.perf_counter() - started) * 1000)
            self.emit("model_call", record.copy())

    def usage(self):
        if not self.calls:
            return None
        def total(field: str):
            values = [call.get(field) for call in self.calls]
            return sum(values) if all(isinstance(value, int) for value in values) else None
        return {
            "calls": len(self.calls),
            "input_tokens": total("input_tokens"),
            "output_tokens": total("output_tokens"),
            "cached_input_tokens": total("cached_input_tokens"),
            "missing_usage_calls": sum(call.get("input_tokens") is None or call.get("output_tokens") is None
                                       for call in self.calls),
        }


class MeteredAdapter(OpenAIAdapter):
    def __init__(self, settings, limit: int, emit, deadline: float | None = None, history=()):
        super().__init__(settings=settings)
        if self.available:
            self._client = self._client.with_options(max_retries=0)
        self.ledger = ProviderLedger(limit, emit, deadline, history)

    def _request(self, method, **kwargs):
        return self.ledger.invoke(method, **kwargs)

    def usage(self):
        return self.ledger.usage()
