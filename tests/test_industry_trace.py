from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from concurrent.futures import ThreadPoolExecutor
from threading import Event, Thread
from types import SimpleNamespace

import pytest

from harness.runtime_store import SQLiteCheckpointStore
from harness.sdk import Final, ModelReply, NativeRuntime
from harness.trace_replay import RecordedTransport, compare
from harness.tracing import Trace, propagation_headers


def test_otlp_export_keeps_parent_and_excludes_input(tmp_path):
    pytest.importorskip('opentelemetry.sdk.trace')
    from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
    seen = []

    class Collector(BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append(self.rfile.read(int(self.headers['Content-Length'])))
            self.send_response(200)
            self.send_header('Content-Length', '0')
            self.end_headers()

        def log_message(self, *_):
            pass

    class Model:
        def count_input(self, *_):
            return 30

        def respond(self, *_, **kwargs):
            assert propagation_headers()['traceparent'].startswith('00-')
            return ModelReply(Final('fixture'), 10, 2)

    with ThreadingHTTPServer(('127.0.0.1', 0), Collector) as collector:
        thread = Thread(target=collector.serve_forever, daemon=True)
        thread.start()
        trace = Trace.otlp(f'http://127.0.0.1:{collector.server_port}/v1/traces')
        try:
            runtime = NativeRuntime(Model(), {}, SQLiteCheckpointStore(tmp_path), version='trace', trace=trace)
            assert runtime.run('sensitive-run-label', 'SENSITIVE PROMPT CONTENT')['status'] == 'succeeded'
            assert trace.provider.force_flush(timeout_millis=4000)
        finally:
            trace.provider.shutdown()
            collector.shutdown()
            thread.join()
    packet, = seen
    assert b'SENSITIVE PROMPT CONTENT' not in packet and b'sensitive-run-label' not in packet
    decoded = ExportTraceServiceRequest.FromString(packet)
    spans = {span.name: span for resource in decoded.resource_spans
             for scope in resource.scope_spans for span in scope.spans}
    assert spans['agentforge.model'].parent_span_id == spans['agentforge.run'].span_id
    assert spans['agentforge.model'].trace_id == spans['agentforge.run'].trace_id


def test_replay_fails_closed_for_a_changed_request():
    import hashlib
    from harness.runtime_store import encode

    query = {'model': 'fixture', 'messages': []}
    digest = hashlib.sha256(encode(query).encode()).hexdigest()
    replay = RecordedTransport([(digest, {'choices': []})])
    with pytest.raises(ValueError):
        replay({'model': 'changed'}, 3)
    assert replay(query, 3) == {'choices': []}
    with pytest.raises(ValueError):
        replay(query, 3)
    result = compare([(1, 'run_completed', {'status': 'succeeded'})],
                     [(1, 'run_completed', {'status': 'failed', 'reason': 'deadline'})])
    assert result['new_failure_classes'] == ['deadline']


def test_concurrent_gateway_spans_use_their_own_model_usage():
    pytest.importorskip('opentelemetry.sdk.trace')
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
    from app.config import Settings
    from harness.model_gateway import MeteredAdapter

    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    trace = Trace(provider)
    adapter = MeteredAdapter(Settings(openai_api_key='local-test'), 2, lambda *_: None)
    first_started, second_finished = Event(), Event()

    def invoke(model, tokens):
        with trace.span('parallel-model'):
            def send(**_):
                if model == 'first':
                    first_started.set()
                    assert second_finished.wait(5)
                return SimpleNamespace(model=model, usage=SimpleNamespace(prompt_tokens=tokens, completion_tokens=1))

            adapter._request(send, model=model)
            if model == 'second':
                second_finished.set()

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(invoke, 'first', 11)
            assert first_started.wait(5)
            second = pool.submit(invoke, 'second', 22)
            second.result(timeout=5)
            first.result(timeout=5)
        gateway = [span for span in exporter.get_finished_spans() if span.name == 'agentforge.gateway.request']
        assert {span.attributes['gen_ai.request.model']: span.attributes['gen_ai.usage.input_tokens']
                for span in gateway} == {'first': 11, 'second': 22}
    finally:
        provider.shutdown()
