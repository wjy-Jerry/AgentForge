"""Produce a blinded industry comparison matrix and pair independent grader receipts."""
from argparse import ArgumentParser
import json
from pathlib import Path

from evaluation.v2_study_plan import estimate


MATRIX = {
    'A': ('langgraph', 'fts5', False, True),
    'B': ('native', 'fts5', False, True),
    'C': ('langgraph', 'hybrid', False, True),
    'D': ('native', 'hybrid', False, True),
    'E': ('native', 'adaptive', False, True),
    'F-skills': ('native', 'hybrid', True, True),
    'G-no-repair': ('native', 'hybrid', False, False),
    'H-mini-adapter': ('mini-swe-agent-adapter', 'fts5', False, True),
}


def plan(blob):
    base = estimate(blob, calls=8, tokens=30_000, tools=24, seconds=180)
    tasks = json.loads(blob)['tasks']
    return {'dataset_revision': base['dataset_revision'], 'manifest_sha256': base['manifest_sha256'],
            'arms': {arm: dict(zip(('scheduler', 'retrieval', 'skills', 'repair'), values, strict=True))
                     for arm, values in MATRIX.items()}, 'per_run': base['per_run'],
            'splits': {split: {'instances': [row['instance_id'] for row in tasks if row['split'] == split],
                               **{key: value * len(MATRIX) // 5 for key, value in envelope.items() if key != 'tasks'}}
                       for split, envelope in base['splits'].items()},
            'status': 'authorization required for inference', 'provider_requests': 0}


def compare(study, reports, split, reference='D'):
    ids = set(study['splits'][split]['instances'])
    if not ids or reports.keys() - study['arms'].keys() or reference not in reports:
        raise ValueError('Expected frozen arms and their reference scorer receipt')
    results = {}
    for arm, report in reports.items():
        resolved = set(report['resolved_ids'])
        errors = set(report.get('error_ids', []))
        if (resolved | errors) - ids or resolved & errors:
            raise ValueError('Grader receipt does not match the frozen split')
        results[arm] = {'resolved': len(resolved), 'resolved_rate': len(resolved)/len(ids), 'errors': len(errors),
                        'wins': sorted(resolved - set(reports[reference]['resolved_ids'])),
                        'losses': sorted(set(reports[reference]['resolved_ids']) - resolved)}
    return {'split': split, 'denominator': len(ids), 'results': results}


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument('manifest', type=Path)
    cli.add_argument('output', type=Path)
    cli.add_argument('--receipts', type=Path)
    cli.add_argument('--split', choices=('development', 'holdout'), default='holdout')
    args = cli.parse_args()
    result = plan(args.manifest.read_bytes())
    if args.receipts:
        reports = {file.stem: json.loads(file.read_text(encoding='utf8')) for file in args.receipts.glob('*.json')}
        result = compare(result, reports, args.split)
    args.output.write_text(json.dumps(result, indent=2)+'\n', encoding='utf8')


if __name__ == '__main__':
    main()
