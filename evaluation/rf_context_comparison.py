"""Compare five retrieval/context arms on identical pinned offline tasks."""

import argparse
import json
from pathlib import Path
import time

from harness.context_budget import ContextItem, pack_context
from harness.repository import Repository
from harness.retrievalforge_client import EvidenceUnavailable, RetrievalForgeBinding, publish_candidate, retrieve_bound


def compare(repo, query, binding, *, limit, token_budget, expected_paths=()):
    storage = {}
    for arm in ('native', 'dense', 'hybrid', 'adaptive', 'none'):
        start = time.perf_counter()
        error = None
        try:
            if arm == 'native':
                evidence = repo.search(query, limit=limit)
            elif arm == 'none':
                evidence = []
            else:
                evidence = retrieve_bound(binding.model_copy(update={'mode': arm}), repo, query, limit, 5)
        except EvidenceUnavailable:
            evidence, error = [], 'external_retrieval_unavailable'
        latency = (time.perf_counter()-start)*1000
        items = [ContextItem('issue', query, pinned=True, source='operator_issue')]
        seen = set()
        paths = {}
        for row in evidence:
            identity = (row['path'], row.get('start'), row.get('end'))
            if identity in seen:
                continue
            seen.add(identity)
            key = f'evidence_{len(paths)}'
            paths[key] = row['path']
            content = {name: row[name] for name in ('path', 'start', 'end', 'symbol', 'text') if name in row}
            source = {'commit': repo.commit, **{name: row[name] for name in ('snapshot', 'entity_id') if name in row}}
            items.append(ContextItem(key, content, priority=100-len(paths), source=source))
        packed = pack_context(items, token_budget)
        included = [paths[item['key']] for item in packed.report['items']
                    if item['key'] in paths and item['disposition'] in {'included', 'pinned'}]
        storage[arm] = {'retrieval_ms': latency, 'error': error, 'paths': list(paths.values()),
                        'included_paths': included, 'estimated_tokens': packed.report['estimated_tokens'],
                        'budget_method': packed.report['method'],
                        'covered_expected_paths': sorted(set(expected_paths).intersection(included))}
    return storage


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--limit', type=int, default=5)
    parser.add_argument('--token-budget', type=int, default=2048)
    args = parser.parse_args()
    tasks = json.loads(args.manifest.read_text(encoding='utf-8'))
    rows = []
    for case in tasks:
        repo = Repository(Path(case['repository']), case['commit'])
        binding = RetrievalForgeBinding.model_validate(case['binding'])
        if 'candidate_source_path' in case:
            binding = publish_candidate(binding, repo, case['candidate_source_path'], case.get('package_sources', ()))
        arms = compare(repo, case['query'], binding, limit=args.limit, token_budget=args.token_budget,
                       expected_paths=case.get('expected_paths', ()))
        rows.append({'task': case['task'], 'commit': repo.commit, 'snapshot': binding.snapshot, 'arms': arms})
    result = {'mode': 'offline_context_comparison', 'provider_requests': 0, 'token_budget': args.token_budget,
              'limit': args.limit, 'tasks': rows}
    args.output.write_text(json.dumps(result, indent=2)+'\n', encoding='utf-8')


if __name__ == '__main__':
    main()
