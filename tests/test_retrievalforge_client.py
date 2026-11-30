import hashlib
import json

import httpx
import pytest

from harness.retrievalforge_client import EvidenceUnavailable, RetrievalForgeBinding, retrieve_bound


class PinnedRepo:
    commit = 'a' * 40
    text = 'def current(): return 1'
    digest = hashlib.sha256(text.encode()).hexdigest()

    def read(self, path, *, start, limit):
        assert (path, start, limit) == ('app.py', 1, 1)
        return {'path': path, 'start': start, 'end': start, 'text': self.text, 'digest': self.digest,
                'commit_sha': self.commit, 'truncated': False}


def test_loopback_snapshot_scope_and_locally_anchored_evidence():
    binding = RetrievalForgeBinding(base_url='http://127.0.0.1:18000', snapshot='b' * 64,
                                    repository='project', dependencies=(('lib', '1.2.3'),))
    repo = PinnedRepo()
    owner = {'kind': 'repository', 'name': 'project', 'revision': repo.commit}
    lib = {'kind': 'package', 'name': 'lib', 'revision': '1.2.3'}
    manifest = {'id': binding.snapshot, 'sources': [{'identity': owner, 'files': {'app.py': repo.digest}},
                                                   {'identity': lib, 'files': {}}]}
    evidence = {'path': 'app.py', 'start_line': 1, 'end_line': 1, 'symbol': 'current', 'id': 'stable-id',
                'code': 'untrusted remote code', 'owner': owner}
    response = {'snapshot_id': binding.snapshot, 'results': [evidence, evidence | {'owner': lib}]}
    sent = []

    def handler(request):
        sent.append(request.method)
        if request.method == 'GET':
            return httpx.Response(200, json=manifest)
        assert json.loads(request.content)['snapshot'] == binding.snapshot
        return httpx.Response(200, json=response)

    transport = httpx.MockTransport(handler)
    hits = retrieve_bound(binding, repo, 'current()', 2, 3, transport=transport)
    assert len(hits) == 1 and hits[0]['text'] == repo.text and hits[0]['snapshot'] == binding.snapshot
    assert sent == ['GET', 'POST']
    lib['revision'] = '1.2.4'
    with pytest.raises(EvidenceUnavailable):
        retrieve_bound(binding, repo, 'current()', 2, 3, transport=transport)
    lib['revision'] = '1.2.3'
    manifest['sources'][0]['files']['app.py'] = 'wrong digest'
    with pytest.raises(EvidenceUnavailable):
        retrieve_bound(binding, repo, 'current()', 2, 3, transport=transport)
    with pytest.raises(EvidenceUnavailable):
        retrieve_bound(binding, repo, 'current()', 2, 0, transport=transport)


@pytest.mark.parametrize('endpoint', ['http://localhost:8000', 'https://127.0.0.1:8000',
                                      'http://127.0.0.1:8000/path', 'http://user@127.0.0.1:80'])
def test_binding_does_not_allow_arbitrary_endpoint(endpoint):
    with pytest.raises(ValueError):
        RetrievalForgeBinding(base_url=endpoint, snapshot='b' * 64, repository='project')
