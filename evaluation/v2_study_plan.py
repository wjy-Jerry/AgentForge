"""Validate the blinded Lite manifest and calculate a local V2 study envelope."""
from argparse import ArgumentParser
from collections import Counter
import hashlib
import json
from pathlib import Path

from evaluation.swe_lite_manifest import (
    COMMIT, PUBLIC_FIELDS, REPOSITORIES, VERIFIED, VERIFIED_REVISION, VERIFIED_SHA256, verified_holdout,
)


ARMS = {'A': ('langgraph', 'fts5'), 'B': ('native', 'fts5'), 'C': ('langgraph', 'hybrid'),
        'D': ('native', 'hybrid'), 'E': ('native', 'adaptive')}


def estimate(blob, *, calls, tokens, tools, seconds):
    source = json.loads(blob)
    tasks = source['tasks']
    is_verified = source.get('dataset') == VERIFIED
    cohorts = [('holdout', 1)] if is_verified else [('development', 2), ('holdout', 4)]
    expected = {(repo, split): amount for repo in REPOSITORIES for split, amount in cohorts}
    groups = Counter((task['repo'], task['split']) for task in tasks)
    if groups != expected or len({task['instance_id'] for task in tasks}) != len(tasks):
        raise ValueError('Unexpected task identities or split')
    for task in tasks:
        if set(task) != {*PUBLIC_FIELDS, 'split'} or not COMMIT.fullmatch(task['base_commit']):
            raise ValueError('Manifest is unblinded or contains invalid task identity')
    if is_verified and (source.get('revision') != VERIFIED_REVISION
                        or source.get('source_parquet_sha256') != VERIFIED_SHA256
                        or tasks != verified_holdout(tasks)):
        raise ValueError('Verified wave requires the pinned, independent holdout manifest')
    if min(calls, tokens, tools, seconds) < 1:
        raise ValueError('Study limits must be positive')
    splits = {}
    for split, count in Counter(task['split'] for task in tasks).items():
        runs = count * len(ARMS)
        splits[split] = {'tasks': count, 'runs': runs, 'requested_call_allowance': runs*calls,
                         'requested_token_allowance': runs*tokens, 'tool_allowance': runs*tools,
                         'serial_active_time_allowance_seconds': runs*seconds}
    return {'manifest_sha256': hashlib.sha256(blob).hexdigest(), 'dataset_revision': source['revision'],
            'arms': ARMS, 'per_run': {'model_calls': calls, 'tokens': tokens, 'tools': tools, 'seconds': seconds},
            'splits': splits, 'runs': len(tasks)*len(ARMS), 'provider_requests_made': 0,
            'execution': 'awaiting provider authorization; no provider or grader invoked'}


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument('manifest', type=Path)
    cli.add_argument('output', type=Path)
    cli.add_argument('--calls', default=8, type=int)
    cli.add_argument('--tokens', default=30_000, type=int)
    cli.add_argument('--tools', default=24, type=int)
    cli.add_argument('--seconds', default=180, type=int)
    args = cli.parse_args()
    result = estimate(args.manifest.read_bytes(), calls=args.calls, tokens=args.tokens,
                      tools=args.tools, seconds=args.seconds)
    args.output.write_text(json.dumps(result, indent=2)+'\n', encoding='utf-8')


if __name__ == '__main__':
    main()
