"""Optional two-project HTTP check. Requires RetrievalForge on PYTHONPATH."""

import hashlib
import json
import socket
import subprocess
import threading
import time

import httpx
import pytest
import uvicorn

from harness.repository import Repository
from harness.repository_patch import ChangeSet
from harness.repository_profiles import Profile, RepositoryRunRequest
from harness.repository_sandbox import RepositoryTestResult
from harness.repository_workflow import RepositoryPlan, run_repository
from harness.retrievalforge_client import EvidenceUnavailable, RetrievalForgeBinding, publish_candidate, retrieve_bound
from evaluation.rf_context_comparison import compare


def test_pinned_git_evidence_over_real_loopback(tmp_path, record_property):
    pytest.importorskip('retrievalforge.api')
    np = pytest.importorskip('numpy')
    from retrievalforge.api import Settings, create_app
    from retrievalforge.embedding import EmbeddingRuntime
    from retriever import hybrid_retriever  # Resolve local scoring imports before starting the HTTP fixture.

    assert callable(hybrid_retriever.retrieve_hybrid)

    class OfflineEncoder:
        def prepare(self, texts):
            return [(hashlib.sha256(text.encode()).hexdigest(), text) for text in texts]

        def forward(self, payloads):
            return np.tile(np.array([[1, 0]], dtype=np.float32), (len(payloads), 1))

    sources = tmp_path / 'sources'
    checkout = sources / 'project'
    checkout.mkdir(parents=True)

    def git(*args):
        return subprocess.check_output(['git', '-C', str(checkout), '-c', 'user.email=test@example.invalid',
                                        '-c', 'user.name=Offline fixture', *args], text=True).strip()

    git('init', '-q')
    (checkout / 'helpers.py').write_bytes(b'def lookup():\n    return 1\n')
    git('add', 'helpers.py')
    git('commit', '-qm', 'pin test source')
    commit = git('rev-parse', 'HEAD')
    repo = Repository(checkout, commit)
    state = tmp_path / 'state'
    app = create_app(Settings(sources, state, tmp_path, 'fixture', experimental_search=True),
                     runtime=EmbeddingRuntime(state / 'embeddings.sqlite3', OfflineEncoder))
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        listener.listen()
        url = f'http://127.0.0.1:{listener.getsockname()[1]}'
        server = uvicorn.Server(uvicorn.Config(app, log_level='warning'))
        thread = threading.Thread(target=server.run, kwargs={'sockets': [listener]}, daemon=True)
        thread.start()
        try:
            with httpx.Client(base_url=url, timeout=60, trust_env=False) as client:
                for _ in range(100):
                    if server.started:
                        break
                    time.sleep(.05)
                response = client.post('/v1/snapshots', json={'sources': [
                    {'kind': 'repository', 'name': 'project', 'path': 'project', 'revision': commit}]})
                response.raise_for_status()
                snapshot = response.json()['id']
                # Warm snapshot preparation outside the deadline for the bound workflow call.
                client.post('/v1/retrieve', json={'snapshot': snapshot, 'query': 'lookup definition'}).raise_for_status()
            binding = RetrievalForgeBinding(base_url=url, snapshot=snapshot, repository='project', timeout_seconds=5)
            assert retrieve_bound(binding, repo, 'lookup definition', 3, 6)[0]['text'] == 'def lookup():\n    return 1'
            compared = compare(repo, 'lookup()', binding, limit=3, token_budget=512, expected_paths=('helpers.py',))
            assert {arm: detail['covered_expected_paths'] for arm, detail in compared.items()} == {
                'native': ['helpers.py'], 'dense': ['helpers.py'], 'hybrid': ['helpers.py'],
                'adaptive': ['helpers.py'], 'none': []}
            workflow_arms(repo, binding, tmp_path, record_property)
            mismatched = binding.model_copy(update={'dependencies': (('nonexistent', '2'),)})
            with pytest.raises(EvidenceUnavailable):
                retrieve_bound(mismatched, repo, 'lookup definition', 3, 6)
            (checkout / 'helpers.py').write_bytes(b'def lookup():\n    return 2\n')
            git('commit', '-qam', 'pin candidate version')
            candidate = Repository(checkout, git('rev-parse', 'HEAD'))
            updated = publish_candidate(binding, candidate, 'project')
            assert updated.snapshot != binding.snapshot
            assert 'return 2' in retrieve_bound(updated, candidate, 'lookup()', 3, 6)[0]['text']
            assert 'return 1' in retrieve_bound(binding, repo, 'lookup()', 3, 6)[0]['text']
            with pytest.raises(EvidenceUnavailable):
                retrieve_bound(binding, candidate, 'lookup()', 3, 6)
        finally:
            server.should_exit = True
            thread.join(timeout=8)


def workflow_arms(repo, binding, tmp_path, record_property):
    """Exercise both schedulers and each retrieval arm against the same Git fixture."""
    class ScriptedController:
        def generate_json(self, **kwargs):
            context = json.loads(kwargs['user'])
            assert 'DO_NOT_EXPOSE_ACCEPTANCE' not in kwargs['user']
            if kwargs['schema'] is RepositoryPlan:
                return {'acceptance': ['lookup() returns 2'],
                        'reads': [{'name': 'search', 'argument': 'lookup()'}],
                        'steps': [{'id': 'update', 'goal': 'Update lookup return value', 'paths': ['helpers.py'], 'after': []}]}
            assert kwargs['schema'] is ChangeSet
            assert 'return 1' in context['path_0']['text']
            return {'workspace_version': context['workspace_version'], 'edits': [{'operation': 'replace',
                    'path': 'helpers.py', 'old': 'return 1', 'new': 'return 2'}]}

    class OfflineAcceptance:
        def probe(self):
            return 'scripted-acceptance'

        def test(self, candidate, *, selector, hidden, timeout):
            passed = hidden is None or 'return 2' in (candidate / 'helpers.py').read_text(encoding='utf-8')
            return RepositoryTestResult(int(not passed), {'tests': 1, 'failures': int(not passed), 'errors': 0, 'skipped': 0})

    hidden = tmp_path / 'hidden.py'
    hidden.write_text('DO_NOT_EXPOSE_ACCEPTANCE', encoding='utf-8')
    profile = Profile(source=repo.source, commit=repo.commit, hidden=hidden,
                      issue='Fix lookup() to return 2.', write_roots=('helpers.py',), retrieval='fts5')
    request = RepositoryRunRequest(task='paired-fixture', engine='parallel')
    rows = []
    for arm, scheduler, remote in [('A', 'langgraph', None), ('B', 'native', None),
                                   ('C', 'langgraph', 'hybrid'), ('D', 'native', 'hybrid'), ('E', 'native', 'adaptive')]:
        active = binding.model_copy(update={'mode': remote}) if remote else None
        selected = profile.model_copy(update={'workflow_backend': scheduler, 'retrievalforge': active})
        events = []
        emit = lambda kind, data: events.append((kind, data))
        folder = tmp_path / f'arm-{arm}'
        start = time.perf_counter()
        waiting = run_repository(request, selected, folder, emit, model=ScriptedController(), backend=OfflineAcceptance())
        assert waiting['waiting_approval'] and not (folder / 'change.patch').exists()
        finished = run_repository(request, selected, folder, emit, approval=True)
        assert finished['completed']
        external = [data for kind, data in events if kind == 'external_retrieval']
        assert any(row['status'] == 'hit' for row in external) == bool(remote)
        rows.append({'arm': arm, 'backend': scheduler, 'retrieval': remote or 'fts5',
                     'elapsed_ms': (time.perf_counter() - start) * 1000,
                     'patch': finished['patch_sha256'], 'external_events': external})
    assert len({row['patch'] for row in rows}) == 1
    record_property('paired_workflow_arms', json.dumps(rows))
