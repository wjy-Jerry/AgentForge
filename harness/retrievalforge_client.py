"""Optional, locally anchored RetrievalForge evidence for repository workflows."""

from __future__ import annotations

import json
from typing import Literal
import time
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator

from harness.retrieval_evidence import DependencyEvidence, RetrievalEvidence
from harness.tracing import propagation_headers


class RetrievalForgeBinding(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)
    base_url: str
    snapshot: str = Field(pattern=r'^[0-9a-f]{64}$')
    repository: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._/-]{0,127}$')
    dependencies: tuple[tuple[str, str], ...] = Field(default=(), max_length=32)
    timeout_seconds: float = Field(default=1, gt=0, le=5, allow_inf_nan=False)
    mode: Literal['hybrid', 'dense', 'adaptive'] = 'hybrid'

    @field_validator('base_url')
    @classmethod
    def require_loopback(cls, value):
        url = urlsplit(value)
        if (url.scheme != 'http' or url.hostname not in {'127.0.0.1', '::1'} or url.port is None
                or url.username or url.password or url.path not in ('', '/') or url.query or url.fragment):
            raise ValueError('Expected an HTTP loopback address and port')
        return value.rstrip('/')


class EvidenceUnavailable(ValueError):
    def __init__(self, message, reason='scope_or_evidence'):
        super().__init__(message)
        self.reason = reason


def scope(owner):
    return owner['kind'], owner['name'], owner['revision']


def snapshot_files(manifest, snapshot, expected):
    owners = {scope(row['identity']): row['files'] for row in manifest['sources']}
    if manifest['id'] != snapshot or set(owners) != expected or len(owners) != len(manifest['sources']):
        raise EvidenceUnavailable('Snapshot source binding differs')
    return owners


def publish_candidate(binding, repo, source_path, package_sources=(), *, timeout=120):
    """Index a deliberately staged candidate Git commit. Caller owns the service's input paths."""
    if not 0 < timeout <= 130:
        raise ValueError('Invalid candidate indexing timeout')
    packages = [{**record, 'kind': 'package'} for record in package_sources]
    if sorted((record['name'], record['revision']) for record in packages) != sorted(binding.dependencies):
        raise ValueError('Candidate indexing must use the same dependency release set')
    own = ('repository', binding.repository, repo.commit)
    expected = {own, *(scope(record) for record in packages)}
    request = {'parent': binding.snapshot, 'sources': [dict(kind='repository', name=binding.repository,
               revision=repo.commit, path=source_path), *packages]}
    deadline = time.monotonic() + timeout
    try:
        with httpx.Client(base_url=binding.base_url, trust_env=False) as client:
            receipt = request_json(client, 'POST', '/v1/snapshots', deadline, request)
            candidate = RetrievalForgeBinding.model_validate(binding.model_dump() | {'snapshot': receipt['id']})
            info = request_json(client, 'GET', f'/v1/snapshots/{candidate.snapshot}', deadline)
            snapshot_files(info, candidate.snapshot, expected)
        return candidate
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise EvidenceUnavailable('Candidate snapshot could not be verified') from error


def request_json(client, method, path, deadline, payload=None):
    limit = 8 * 1024**2
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise EvidenceUnavailable('Request deadline reached', 'deadline')
    buffer = bytearray()
    with client.stream(method, path, json=payload, timeout=remaining, headers=propagation_headers()) as response:
        response.raise_for_status()
        for chunk in response.iter_bytes(65536):
            if time.monotonic() >= deadline:
                raise EvidenceUnavailable('Request deadline reached', 'deadline')
            if len(buffer) + len(chunk) > limit:
                raise EvidenceUnavailable('Response limit reached', 'response_size')
            buffer.extend(chunk)
    return json.loads(buffer)


class BoundRetrievalClient:
    """One loopback connection pool and immutable manifest per repository run."""

    def __init__(self, binding, *, transport=None):
        self.binding = binding
        self.client = httpx.Client(base_url=binding.base_url, transport=transport, trust_env=False,
                                   limits=httpx.Limits(max_connections=2, max_keepalive_connections=2))
        self.manifest = None

    def close(self):
        self.client.close()

    def search(self, repo, query, limit, *, remaining):
        if not 1 <= limit <= 12:
            raise ValueError('Retrieval limit outside the local search contract')
        binding = self.binding
        deadline = time.monotonic() + min(binding.timeout_seconds, remaining)
        own = ('repository', binding.repository, repo.commit)
        expected = {own, *(('package', name, revision) for name, revision in binding.dependencies)}
        try:
            if self.manifest is None:
                path = f'/v1/snapshots/{binding.snapshot}'
                try:
                    manifest = request_json(self.client, 'GET', path, deadline)
                except httpx.ConnectError:
                    manifest = request_json(self.client, 'GET', path, deadline)
                snapshot_files(manifest, binding.snapshot, expected)
                self.manifest = manifest
            owners = snapshot_files(self.manifest, binding.snapshot, expected)
            payload = {'snapshot': binding.snapshot, 'query': query[:8000], 'top_k': limit}
            if binding.mode != 'hybrid':
                payload['mode'] = binding.mode
            response = request_json(self.client, 'POST', '/v1/retrieve', deadline, payload)
            return self._evidence(response, repo, limit, own, owners)
        except EvidenceUnavailable:
            raise
        except httpx.TimeoutException as error:
            raise EvidenceUnavailable('Retrieval deadline reached', 'deadline') from error
        except httpx.HTTPStatusError as error:
            reason = 'busy' if error.response.status_code == 429 else 'http_status'
            raise EvidenceUnavailable('Retrieval service returned an error', reason) from error
        except httpx.HTTPError as error:
            raise EvidenceUnavailable('Retrieval service unavailable', 'connection') from error
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            raise EvidenceUnavailable('Retrieval evidence could not be verified') from error

    def _evidence(self, response, repo, limit, own, owners):
        binding = self.binding
        mode = response.get('mode_used', binding.mode)
        allowed_modes = {'symbol', 'hybrid'} if binding.mode == 'adaptive' else {binding.mode}
        if (mode not in allowed_modes or response['snapshot_id'] != binding.snapshot
                or len(response['results']) > limit):
            raise EvidenceUnavailable('Unexpected retrieval scope')
        results = []
        for row in response['results']:
            owner = scope(row['owner'])
            if owner not in owners:
                raise EvidenceUnavailable('Result owner does not belong to the bound snapshot')
            if owner != own:
                continue  # The repository workflow's source and patch allowances are local Git only.
            path, start, end = row['path'], row['start_line'], row['end_line']
            if type(start) is not int or type(end) is not int or not 1 <= start <= end:
                raise EvidenceUnavailable('Invalid evidence line range')
            local = repo.read(path, start=start, limit=min(end-start+1, 60))
            if local['digest'] != owners[own].get(path) or not local['text']:
                raise EvidenceUnavailable('Evidence file differs from the pinned Git blob')
            edges = tuple(DependencyEvidence(edge['target'], edge['kind']) for edge in row.get('outgoing', [])[:24])
            evidence = RetrievalEvidence(binding.repository, repo.commit, binding.snapshot, row['id'], path, row['symbol'],
                                         start, local['end'], local['text'], row.get('score'), edges,
                                         f'retrievalforge:{mode}', 'pinned_git_blob')
            results.append(local | evidence.annotations() | {'symbol': row['symbol'],
                                    'lines': f"{start}-{local['end']}",
                                    'truncated': local['truncated'] or local['end'] < end})
        return results


def retrieve_bound(binding, repo, query, limit, remaining, *, transport=None):
    client = BoundRetrievalClient(binding, transport=transport)
    try:
        return client.search(repo, query, limit, remaining=remaining)
    finally:
        client.close()
