from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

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
