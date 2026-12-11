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
LITE = 'SWE-bench/SWE-bench_Lite'
VERIFIED = 'SWE-bench/SWE-bench_Verified'
VERIFIED_REVISION = '78f471bf655a3137b2e8a75af1501690ec009ec3'
VERIFIED_SHA256 = '030cfd7f2a704c4c0226e7f104c725a3b41230b1d3517f9c915ad7ea5be3fa25'
VERIFIED_SEED = 'agentforge-swe-verified-holdout-v1'
FROZEN_LITE = Path(__file__).resolve().parents[1] / 'docs/flagship/SWE-Lite-Blinded-Manifest.json'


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


def verified_holdout(rows):
    lite = json.loads(FROZEN_LITE.read_text(encoding='utf-8'))
    excluded = {task['instance_id'] for task in lite['tasks']}
    eligible = {}
    for row in rows:
        task_id = row['instance_id']
        if (task_id in excluded or row['repo'] not in REPOSITORIES
                or SECURITY_TERMS.search(row['problem_statement'])):
            continue
        if task_id in eligible or not COMMIT.fullmatch(row['base_commit']):
            raise ValueError('Invalid or repeated Verified task identity')
        eligible[task_id] = {key: row[key] for key in PUBLIC_FIELDS}
    # One task per repository prevents a single test runner from dominating the pilot.
    selected = []
    for repo in REPOSITORIES:
        candidates = [task for task in eligible.values() if task['repo'] == repo]
        if not candidates:
            raise ValueError(f'No independent Verified task for {repo}')
        task = min(candidates, key=lambda task: hashlib.sha256(
            f'{VERIFIED_SEED}:{task["instance_id"]}'.encode()).digest())
        selected.append(task | {'split': 'holdout'})
    return selected


def read_dataset(raw, dataset, columns=None):
    import pyarrow as pa

    with pa.BufferReader(raw) as source:
        if dataset == VERIFIED:
            from pyarrow import parquet

            return parquet.read_table(source, columns=columns)
        with pa.ipc.open_stream(source) as stream:
            if columns is None:
                return stream.read_all()
            return pa.Table.from_batches(
                (batch.select(columns) for batch in stream),
                schema=pa.schema([stream.schema.field(name) for name in columns]),
            )


def build_manifest(source, dataset, revision):
    if not COMMIT.fullmatch(revision):
        raise ValueError('Provide the resolved dataset revision')
    raw = source.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if dataset == VERIFIED and (revision != VERIFIED_REVISION or digest != VERIFIED_SHA256):
        raise ValueError('Verified data differs from the pinned dataset revision or SHA-256')
    rows = read_dataset(raw, dataset, list(PUBLIC_FIELDS)).to_pylist()
    if dataset == VERIFIED:
        tasks = verified_holdout(rows)
        result = {'source_parquet_sha256': digest, 'selection_seed': VERIFIED_SEED,
                  'selection_per_repo': 1}
    else:
        tasks = public_tasks(rows)
        result = {'source_arrow_sha256': digest, 'selection_seed': SPLIT_SEED,
                  'selection_per_repo': 6}
    return {'dataset': dataset, 'source_split': 'test', 'revision': revision, **result,
            'tasks': tasks, 'counts': dict(Counter(task['split'] for task in tasks))}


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
    verified = sub.add_parser('select-verified')
    verified.add_argument('--parquet', type=Path, required=True)
    verified.add_argument('--output', type=Path, required=True)
    export = sub.add_parser('export')
    export.add_argument('--manifest', type=Path, required=True)
    export.add_argument('--patches', type=Path, required=True)
    export.add_argument('--arm', required=True)
    export.add_argument('--output', type=Path, required=True)
    args = cli.parse_args()
    if args.cmd in {'select', 'select-verified'}:
        try:
            result = (build_manifest(args.arrow, LITE, args.revision) if args.cmd == 'select'
                      else build_manifest(args.parquet, VERIFIED, VERIFIED_REVISION))
        except ValueError as error:
            cli.error(str(error))
        args.output.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    else:
        tasks = json.loads(args.manifest.read_text(encoding='utf-8'))['tasks']
        patches = {path.stem: path.read_bytes() for path in args.patches.glob('*.patch') if path.is_file()}
        rows = list(prediction_rows(tasks, patches, args.arm))
        args.output.write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf-8')
        print(json.dumps({'predictions': len(rows), 'missing': len(tasks)-len(rows)}))


if __name__ == '__main__':
    main()
