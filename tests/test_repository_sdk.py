import ast
import hashlib
from pathlib import Path
import subprocess

from harness.repository_profiles import Profile
from harness.repository_sandbox import RepositoryTestResult
from harness.repository_sdk import repository_agent
from harness.sdk import Final, ModelReply, ToolCall


def test_generic_sdk_proposes_and_verifies_pinned_crossfile_patch(tmp_path):
    source = tmp_path / 'source'
    source.mkdir()

    def git(*args):
        return subprocess.check_output(['git', '-C', str(source), '-c', 'user.name=Fixture',
                                        '-c', 'user.email=test@example.invalid', *args], text=True).strip()

    git('init', '-q')
    (source / 'a.py').write_bytes(b'def left():\n    return 1\n')
    (source / 'b.py').write_bytes(b'def right():\n    return 1\n')
    git('add', '.')
    git('commit', '-qm', 'fixture')
    commit = git('rev-parse', 'HEAD')
    assert len(commit) == 40
    private = tmp_path / 'secret_acceptance.py'
    private.write_text('PRIVATE_SENTINEL', encoding='utf8')
    profile = Profile(source=source, commit=commit, hidden=private, issue='correct two return values',
                      write_roots=('a.py', 'b.py'))

    class Runner:
        def test(self, root, *, selector, hidden, timeout):
            assert timeout > 0
            files = [ast.parse((root / f'{name}.py').read_text(encoding='utf8')) for name in ('a', 'b')]
            results = [tree.body[0].body[0].value.value for tree in files]
            accepted = hidden is None or results == [2, 2]
            return RepositoryTestResult(int(not accepted), {'tests': 1, 'failures': int(not accepted), 'errors': 0})

    class Controller:
        def count_input(self, messages, tools):
            assert 'PRIVATE_SENTINEL' not in str(messages)
            return 20

        def respond(self, messages, tools, **limits):
            if messages[-1]['role'] == 'context':
                evidence, = messages[-1]['data']
                assert evidence['repository_commit'] == commit
                action = ToolCall('verify_patch', {'workspace_version': evidence['workspace_version'], 'edits': [
                    {'path': name, 'operation': 'replace', 'old': 'return 1', 'new': 'return 2'}
                    for name in ['a.py', 'b.py']]})
            else:
                action = Final(messages[-1]['result']['patch'])
            return ModelReply(action, 20, 3)

    run = repository_agent(profile, Controller(), tmp_path / 'runtime', Runner(),
                           run_id='fixture-task', task=profile.issue)
    state = run()
    assert state['status'] == 'waiting_approval'
    assert not list((tmp_path / 'runtime' / 'verified-patches').glob('*/*'))
    resumed = repository_agent(profile, Controller(), tmp_path / 'runtime', Runner(),
                               run_id='fixture-task', task=profile.issue)
    result = resumed(approval=(state['action']['id'], True))
    assert result['status'] == 'succeeded'
    patch, = (tmp_path / 'runtime' / 'verified-patches').glob(f'*/{result["result"]}')
    assert hashlib.sha256(patch.read_bytes()).hexdigest() == result['result']
    git('apply', '--check', str(patch))
    assert git('status', '--porcelain') == ''
