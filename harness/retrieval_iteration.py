"""Bounded evidence-led follow-up queries for a version-bound provider."""
import re
import time

from harness.retrievalforge_client import EvidenceUnavailable


def retrieve_iteratively(provider, repo, question, limit, *, deadline, rounds=2, sufficient_paths=2):
    if not 1 <= rounds <= 3 or not 1 <= sufficient_paths <= limit <= 12:
        raise ValueError('Invalid evidence loop limits')
    found, used = {}, set()
    query = question
    for _ in range(rounds):
        remaining = deadline - time.perf_counter()
        if remaining <= 0:
            if not found:
                raise EvidenceUnavailable('Evidence deadline expired', 'deadline')
            break
        try:
            evidence = provider.search(repo, query, limit, remaining=remaining)
        except EvidenceUnavailable:
            if not found:
                raise
            break
        for entry in evidence:
            key = entry['path'], entry['start'], entry['end'], entry['code_digest']
            found.setdefault(key, entry)
        if len(found) >= limit or len({row['path'] for row in found.values()}) >= sufficient_paths:
            break
        symbols = [row.get('symbol') for row in evidence]
        hints = [name for name in symbols if isinstance(name, str) and re.fullmatch(r'[A-Za-z_]\w*(?:\.\w+)*', name)
                 and len(name) <= 100 and name not in used]
        if not hints:
            break
        used.update(hints)
        query = f'{question[:7600]}\nRelated definitions and callers: {", ".join(hints[:3])}'
    return list(found.values())[:limit]
