"""Opt-in OpenTelemetry export for sanitized AgentForge execution metadata."""
from contextlib import contextmanager
import hashlib
import time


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
            try:
                yield span
            except Exception as exc:
                span.set_attribute('error.type', type(exc).__name__)
                span.set_status(Status(StatusCode.ERROR))
                raise
            finally:
                span.set_attribute('agentforge.elapsed_ms', (time.monotonic() - start) * 1000)

    def run(self, run_id):
        return hashlib.sha256(run_id.encode()).hexdigest()


def propagation_headers():
    try:
        from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
    except ImportError:
        return {}
    headers = {}
    TraceContextTextMapPropagator().inject(headers)
    return headers
