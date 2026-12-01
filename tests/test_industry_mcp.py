import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
from threading import Thread

import pytest

from harness.mcp_registry import MCPRegistry, ServerConfig
from harness.mcp_tools import ToolPolicyError


def test_retrievalforge_stdio_interop():
    import anyio
    import mcp

    path = os.environ.get('RF_MCP_SCRIPT')
    if not path:
        pytest.skip('Set RF_MCP_SCRIPT to RetrievalForge mcp_server.py')
    snapshot = 'a' * 64
    commit = 'b' * 40
    code = 'def hello(): return 1'
    owner = {'kind': 'repository', 'name': 'fixture', 'revision': commit}
    entity = 'hello@app.py@' + 'c' * 64
    hashed = hashlib.sha256(code.encode()).hexdigest()
    supplied = {'snapshot_id': snapshot, 'results': [{'id': entity, 'owner': owner, 'path': 'app.py',
                'code': code, 'code_sha256': hashed, 'start_line': 1, 'end_line': 1,
                'code_truncated': False, 'outgoing': []}]}
    prefix = f'/v1/snapshots/{snapshot}'
    parent = '00-' + '1'*32 + '-' + '2'*16 + '-01'
    forwarded = []

    class HTTP(BaseHTTPRequestHandler):
        def send(self, value):
            body = json.dumps(value).encode()
            self.send_response(200)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            forwarded.append(self.headers.get('traceparent'))
            if self.path == prefix:
                self.send({'id': snapshot, 'sources': [{'identity': owner, 'files': {'app.py': hashed}}]})
            else:
                self.send(supplied)

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            assert body['snapshot'] == snapshot
            self.send(supplied)

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(('127.0.0.1', 0), HTTP) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        dependency = str(Path(mcp.__file__).resolve().parents[1])
        runner = f'import runpy,sys;sys.path.insert(0,{dependency!r});runpy.run_path({path!r},run_name="__main__")'
        args = ['-c', runner, '--base-url', f'http://127.0.0.1:{server.server_port}',
                '--snapshot', snapshot, '--source', 'repository', 'fixture', commit]

        async def check():
            params = mcp.StdioServerParameters(command=sys.executable, args=args)
            async with mcp.Client(params, read_timeout_seconds=8) as independent:
                names = {tool.name for tool in (await independent.list_tools()).tools}
                assert names == {'search_code', 'lookup_symbol', 'get_dependencies'}
                answer = await independent.call_tool('get_dependencies', {'entity_id': entity},
                                                     meta={'traceparent': parent})
                assert not answer.is_error
                assert forwarded == [parent, parent]
            schema = {'type': 'object', 'properties': {'query': {'type': 'string'}},
                      'required': ['query'], 'additionalProperties': False}
            registry = MCPRegistry([ServerConfig(namespace='rf', command=Path(sys.executable), args=args,
                                  timeout_seconds=15, tools={'search_code': schema})])
            async with registry.session('rf') as active:
                assert active.tools() == ['rf.search_code']
                with pytest.raises(ToolPolicyError):
                    await active.call('rf.get_dependencies', {'entity_id': entity})
                with pytest.raises(ToolPolicyError):
                    await active.call('rf.search_code', {'query': 1})
                answer = await active.call('rf.search_code', {'query': 'hello'})
                assert answer['results'][0]['file_sha256'] == hashed

        try:
            anyio.run(check)
        finally:
            server.shutdown()
            thread.join()
