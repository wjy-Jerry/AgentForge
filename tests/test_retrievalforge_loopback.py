"""Optional two-project HTTP check. Requires RetrievalForge on PYTHONPATH."""

import hashlib
import socket
import subprocess
import threading
import time

import httpx
import pytest
import uvicorn

from harness.repository import Repository
from harness.retrievalforge_client import EvidenceUnavailable, RetrievalForgeBinding, publish_candidate, retrieve_bound
from evaluation.rf_context_comparison import compare


def test_pinned_git_evidence_over_real_loopback(tmp_path):
    pytest.importorskip('retrievalforge.api')
    np = pytest.importorskip('numpy')
    from retrievalforge.api import Settings, create_app
    from retrievalforge.embedding import EmbeddingRuntime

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
                # Warm lazy imports outside the deadline for the bound workflow call.
                client.post('/v1/retrieve', json={'snapshot': snapshot, 'query': 'lookup definition'}).raise_for_status()
            binding = RetrievalForgeBinding(base_url=url, snapshot=snapshot, repository='project', timeout_seconds=5)
            assert retrieve_bound(binding, repo, 'lookup definition', 3, 6)[0]['text'] == 'def lookup():\n    return 1'
            compared = compare(repo, 'lookup()', binding, limit=3, token_budget=512, expected_paths=('helpers.py',))
            assert {arm: detail['covered_expected_paths'] for arm, detail in compared.items()} == {
                'native': ['helpers.py'], 'dense': ['helpers.py'], 'hybrid': ['helpers.py'],
                'adaptive': ['helpers.py'], 'none': []}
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
