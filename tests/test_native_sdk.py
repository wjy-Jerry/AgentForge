from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from harness.runtime_store import RunBusy, SQLiteCheckpointStore
from harness.sdk import ExecutionPolicy, Final, ModelReply, NativeRuntime, RetryableRead, Tool, ToolCall
from harness.artifacts import FileArtifacts


class Controller:
    def count_input(self, messages, tools):
        return 2

    def respond(self, messages, tools, **kwargs):
        assert kwargs['timeout'] > 0
        action = Final(messages[-1]['result']) if messages[-1]['role'] == 'tool' else ToolCall(tools[0]['name'], {'n': 4})
        return ModelReply(action, 2, 1)


class NativeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.store = SQLiteCheckpointStore(self.directory)

    def build(self, invoke, *, effect='read', policy=ExecutionPolicy()):
        return NativeRuntime(Controller(), {'sample': Tool(dict, invoke, effect)}, self.store, version='1', policy=policy)

    def test_read_retry_and_completed_checkpoint_do_not_replay(self):
        calls = []

        def invoke(arguments, call):
            calls.append(call.id)
            if len(calls) == 1:
                raise RetryableRead('internal details never enter events')
            return arguments['n'] + 3

        sdk = self.build(invoke)
        result = sdk.run('r', 'calculate')
        self.assertEqual((result['status'], result['result'], result['tool_calls'], result['tokens']), ('succeeded', 7, 2, 6))
        self.assertEqual(sdk.run('r', 'calculate'), result)
        self.assertEqual(calls, ['r:1', 'r:1'])
        self.assertNotIn('internal details', str(self.store.events('r')))
        with self.assertRaises(ValueError):
            sdk.run('r', 'changed')

    def test_approval_denial_wrong_id_and_process_ownership(self):
        calls = []
        sdk = self.build(lambda data, call: calls.append(call.id) or True, effect='write')
        with self.store.claim('r'), self.assertRaises(RunBusy):
            sdk.run('r', 'write')
        with self.assertRaises(ValueError):
            sdk.run('r', 'write', approval=('r:1', True))
        self.assertEqual(sdk.run('r', 'write')['status'], 'waiting_approval')
        with self.assertRaises(ValueError):
            sdk.run('r', 'write', approval=('r:2', True))
        self.assertEqual(sdk.run('r', 'write', approval=('r:1', False))['status'], 'rejected')
        self.assertEqual(calls, [])
        self.assertEqual(sdk.run('s', 'write')['status'], 'waiting_approval')
        self.assertEqual(sdk.run('s', 'write', approval=('s:1', True))['result'], True)
        self.assertEqual(calls, ['s:1'])

    def test_budget_and_cancellation_are_checked_before_effects(self):
        applied = []
        sdk = self.build(lambda data, call: applied.append(call.id), policy=ExecutionPolicy(total_tokens=2))
        self.assertEqual(sdk.run('r', 'limited')['reason'], 'token_limit')
        self.assertEqual(sdk.run('s', 'cancelled', cancelled=lambda: True)['status'], 'cancelled')
        self.assertEqual(applied, [])

    def test_bad_tool_arguments_do_not_run(self):
        def invalid(_):
            raise ValueError('raw private details')

        native = NativeRuntime(Controller(), {'sample': Tool(invalid, lambda *_: self.fail('unexpected call'))},
                               self.store, version='invalid-arguments')
        self.assertEqual(native.run('r', 'invalid')['status'], 'failed')
        self.assertNotIn('raw private details', str(self.store.events('r')))

    def test_context_and_verified_artifact_are_bound_to_the_checkpoint(self):
        contexts = []
        artifacts = FileArtifacts(self.directory / 'artifacts')

        def context(task, *, timeout):
            self.assertGreater(timeout, 0)
            contexts.append(task)
            return [{'path': 'reference.txt', 'text': 'fixture value'}]

        runtime = NativeRuntime(Controller(), {'sample': Tool(dict, lambda args, _: args['n'])},
                                self.store, version='artifact-test-v1', context=context, artifacts=artifacts,
                                verifier=lambda result: result == 4)
        state = runtime.run('r', 'calculate')
        self.assertEqual(state['status'], 'succeeded')
        self.assertEqual(artifacts.read(state['artifact']), b'4')
        self.assertEqual(state['messages'][1]['trust'], 'untrusted')
        self.assertEqual(runtime.run('r', 'calculate'), state)
        self.assertEqual(contexts, ['calculate'])
        self.assertNotIn('fixture value', str(self.store.events('r')))
        with self.assertRaises(ValueError):
            artifacts.read('../outside')

    def test_crash_after_write_leaves_unknown_effect_and_never_replays(self):
        entry = '''
import os, sys
from pathlib import Path
from harness.runtime_store import SQLiteCheckpointStore
from harness.sdk import NativeRuntime, Tool, ToolCall, ModelReply
class Controller:
    def count_input(self, messages, tools): return 2
    def respond(self, messages, tools, **kwargs):
        return ModelReply(ToolCall('sample', {'n': 4}), 2, 1)
def invoke(arguments, call):
    Path(sys.argv[1], 'effect.txt').write_text(call.id)
    os._exit(23)
NativeRuntime(Controller(), {'sample': Tool(dict, invoke, 'write')}, SQLiteCheckpointStore(Path(sys.argv[1])),
              version='1').run('r', 'write', approval=('r:1', True))
'''
        sdk = self.build(lambda *_: self.fail('unknown write must not be replayed'), effect='write')
        self.assertEqual(sdk.run('r', 'write')['status'], 'waiting_approval')
        child = subprocess.run([sys.executable, '-S', '-c', entry, str(self.directory)], timeout=20,
                               cwd=Path(__file__).resolve().parents[1])
        self.assertEqual(child.returncode, 23)
        self.assertEqual((self.directory / 'effect.txt').read_text(), 'r:1')
        reopened = sdk.run('r', 'write')
        self.assertEqual((reopened['status'], reopened['reason']), ('interrupted', 'write_outcome_unknown'))


if __name__ == '__main__':
    unittest.main()
