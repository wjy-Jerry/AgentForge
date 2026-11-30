"""Build blinded task manifests and official prediction files without provider access."""

from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re


REPOSITORIES = ('django/django', 'pytest-dev/pytest', 'sympy/sympy', 'sphinx-doc/sphinx')
PUBLIC_FIELDS = ('instance_id', 'repo', 'base_commit', 'version', 'problem_statement')
SECURITY_TERMS = re.compile(r'\b(?:CVE-\d+|exploit|vulnerability|injection|arbitrary code execution)\b', re.I)
COMMIT = re.compile(r'[0-9a-f]{40}\Z')
SPLIT_SEED = 'agentforge-swe-lite-offline-v1'


def public_tasks(rows):
    seen, selected = set(), []
    for repo in REPOSITORIES:
        candidates = []
        for row in rows:
            if row['repo'] != repo or SECURITY_TERMS.search(row['problem_statement']):
                continue
            task = {key: row[key] for key in PUBLIC_FIELDS}
            if not COMMIT.fullmatch(task['base_commit']) or task['instance_id'] in seen:
                raise ValueError('Invalid or repeated task identity')
            seen.add(task['instance_id'])
            candidates.append(task)
        candidates.sort(key=lambda task: hashlib.sha256(f'{SPLIT_SEED}:{task["instance_id"]}'.encode()).digest())
        if len(candidates) < 6:
            raise ValueError(f'Insufficient eligible rows for {repo}')
        selected.extend(task | {'split': 'development' if ordinal < 2 else 'holdout'}
                        for ordinal, task in enumerate(candidates[:6]))
    return selected


def prediction_rows(tasks, patches, arm):
    """Export user-supplied candidate diffs. Omit missing predictions, recording the count."""
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}', arm):
        raise ValueError('Invalid arm identifier')
    allowed = {task['instance_id'] for task in tasks}
    if patches.keys() - allowed:
        raise ValueError('Candidate patch is outside the fixed manifest')
    for instance_id, raw in sorted(patches.items()):
        if len(raw) > 256_000 or b'\x00' in raw or not raw.startswith(b'diff --git '):
            raise ValueError(f'Invalid candidate diff at {instance_id}')
        yield {'instance_id': instance_id, 'model_name_or_path': arm, 'model_patch': raw.decode('utf-8')}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest='cmd', required=True)
    select = sub.add_parser('select')
    select.add_argument('--arrow', type=Path, required=True)
    select.add_argument('--revision', required=True)
    select.add_argument('--output', type=Path, required=True)
    export = sub.add_parser('export')
    export.add_argument('--manifest', type=Path, required=True)
    export.add_argument('--patches', type=Path, required=True)
    export.add_argument('--arm', required=True)
    export.add_argument('--output', type=Path, required=True)
    args = cli.parse_args()
    if args.cmd == 'select':
        import pyarrow as pa
        from pyarrow import ipc

        if not COMMIT.fullmatch(args.revision):
            cli.error('Provide the resolved dataset revision')
        with pa.memory_map(str(args.arrow), 'r') as source:
            with ipc.open_stream(source) as stream:
                dataset = [row for batch in stream for row in batch.select(list(PUBLIC_FIELDS)).to_pylist()]
        result = {'dataset': 'SWE-bench/SWE-bench_Lite', 'source_split': 'test', 'revision': args.revision,
                  'source_arrow_sha256': hashlib.sha256(args.arrow.read_bytes()).hexdigest(),
                  'selection_seed': SPLIT_SEED, 'selection_per_repo': 6, 'tasks': public_tasks(dataset)}
        result['counts'] = dict(Counter(task['split'] for task in result['tasks']))
        args.output.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    else:
        tasks = json.loads(args.manifest.read_text(encoding='utf-8'))['tasks']
        patches = {path.stem: path.read_bytes() for path in args.patches.glob('*.patch') if path.is_file()}
        rows = list(prediction_rows(tasks, patches, args.arm))
        args.output.write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf-8')
        print(json.dumps({'predictions': len(rows), 'missing': len(tasks)-len(rows)}))


if __name__ == '__main__':
    main()
