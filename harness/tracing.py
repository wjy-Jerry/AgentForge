"""Opt-in OpenTelemetry export for sanitized AgentForge execution metadata."""
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from functools import lru_cache, wraps
import hashlib
import os
import time

_ACTIVE = ContextVar('agentforge_trace', default=None)


class Trace:
    def __init__(self, provider, service='agentforge'):
        self.provider = provider
        self.tracer = provider.get_tracer(service)

    @classmethod
    def otlp(cls, endpoint, service='agentforge'):
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        provider = TracerProvider(resource=Resource.create({'service.name': service}))
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint)))
        return cls(provider, service)

    @contextmanager
    def span(self, operation):
        from opentelemetry.trace import Status, StatusCode

        with self.tracer.start_as_current_span(operation, record_exception=False, set_status_on_exception=False) as span:
            start = time.monotonic()
            active = _ACTIVE.set(self)
            try:
                yield span
            except Exception as exc:
                span.set_attribute('error.type', type(exc).__name__)
                span.set_status(Status(StatusCode.ERROR))
                raise
            finally:
                span.set_attribute('agentforge.elapsed_ms', (time.monotonic() - start) * 1000)
                _ACTIVE.reset(active)

    def run(self, run_id):
        return hashlib.sha256(run_id.encode()).hexdigest()


def observe(operation):
    active = _ACTIVE.get()
    return active.span(operation) if active else nullcontext()


def record_failure(kind):
    """Record a sanitized failure that a traced operation returns as a normal result."""
    if _ACTIVE.get():
        from opentelemetry.trace import Status, StatusCode, get_current_span

        span = get_current_span()
        span.set_attribute('error.type', kind)
        span.set_status(Status(StatusCode.ERROR))


@lru_cache(maxsize=1)
def configured_trace(endpoint):
    return Trace.otlp(endpoint)


def traced(operation, *, entry=False):
    def decorate(function):
        @wraps(function)
        def invoke(*args, **kwargs):
            result = observe(operation)
            endpoint = os.environ.get('HARNESS_OTLP_TRACES_ENDPOINT') if entry and not _ACTIVE.get() else None
            if endpoint:
                result = configured_trace(endpoint).span(operation)
            with result:
                return function(*args, **kwargs)
        return invoke
    return decorate


def propagation_headers():
    try:
        from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
    except ImportError:
        return {}
    headers = {}
    TraceContextTextMapPropagator().inject(headers)
    return headers
