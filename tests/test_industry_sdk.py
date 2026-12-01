import json
from pathlib import Path
import unittest
from tempfile import TemporaryDirectory

from harness.function_model import Capabilities, FunctionModel, choose_model
from harness.runtime_store import SQLiteCheckpointStore
from harness.sdk import NativeRuntime, Tool


class FunctionProtocolTests(unittest.TestCase):
    def test_streaming_two_calls_preserve_ids_approval_and_resume(self):
        sent = []
        writes = []

        def send(payload, timeout):
            self.assertGreater(timeout, 0)
            sent.append(payload)
            if len(sent) == 2:
                messages = payload['messages']
                self.assertEqual([item['tool_call_id'] for item in messages if item['role'] == 'tool'],
                                 ['read-id', 'write-id'])
                self.assertEqual([item['id'] for item in messages[1]['tool_calls']], ['read-id', 'write-id'])
                self.assertEqual(json.loads(messages[-1]['content']), {'updated': True})
                return [{'choices': [{'delta': {'content': 'finished'}, 'finish_reason': 'stop'}]},
                        {'choices': [], 'usage': {'prompt_tokens': 30, 'completion_tokens': 3}}]
            return [{'choices': [{'delta': {'tool_calls': [
                         {'index': 0, 'id': 'read-id', 'type': 'function',
                          'function': {'name': 'read_key', 'arguments': '{"a":'}},
                         {'index': 1, 'id': 'write-id', 'type': 'function',
                          'function': {'name': 'save_key', 'arguments': '{"b":'}}]},
                         'finish_reason': None}]},
                    {'choices': [{'delta': {'tool_calls': [{'index': 1, 'function': {'arguments': '2}'}},
                                                           {'index': 0, 'function': {'arguments': '1}'}}]},
                                  'finish_reason': 'tool_calls'}]},
                    {'choices': [], 'usage': {'prompt_tokens': 20, 'completion_tokens': 10}}]

        tools = {'read_key': Tool(dict, lambda args, _: args['a']),
                 'save_key': Tool(dict, lambda args, invocation: writes.append(args['b']) or {'updated': True},
                                  effect='write')}
        with TemporaryDirectory() as directory:
            store = SQLiteCheckpointStore(Path(directory))
            native = NativeRuntime(FunctionModel('fixture', send, stream=True, multiple_tools=True),
                                   tools, store, version='1')
            state = native.run('multi', 'example')
            self.assertEqual((state['status'], state['action']['id']), ('waiting_approval', 'multi:1:2'))
            self.assertEqual(writes, [])
            self.assertEqual(native.run('multi', 'example', approval=('multi:1:2', True))['result'], 'finished')
            self.assertEqual(writes, [2])
            self.assertEqual(len(sent), 2)

    def test_malformed_turn_is_rejected_before_first_tool(self):
        steps = []

        def send(*_):
            call = {'id': 'same', 'type': 'function', 'function': {'name': 'read', 'arguments': '{}'}}
            return {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [call, call]}}],
                    'usage': {'prompt_tokens': 1, 'completion_tokens': 1}}

        with TemporaryDirectory() as directory:
            runtime = NativeRuntime(FunctionModel('fixture', send, multiple_tools=True),
                                    {'read': Tool(dict, lambda *_: steps.append(1))},
                                    SQLiteCheckpointStore(Path(directory)), version='1')
            self.assertEqual(runtime.run('bad', 'example')['status'], 'failed')
            self.assertFalse(steps)
        caps = {'unsupported': Capabilities(False, True, True), 'compatible': Capabilities(True, True, False)}
        self.assertEqual(choose_model(list(caps), caps, streaming=True), 'compatible')
        with self.assertRaises(ValueError):
            choose_model(list(caps), caps, multiple_tools=True)
