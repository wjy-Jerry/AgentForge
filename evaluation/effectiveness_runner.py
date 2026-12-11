"""Run explicit, budgeted SWE-bench Lite waves and export blinded patch predictions."""
from argparse import ArgumentParser
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import random
import re
import time

from evaluation.industry_study import MATRIX, plan
from evaluation.phase6_store import ExperimentStore, _atomic
from evaluation.swe_lite_manifest import SECURITY_TERMS, VERIFIED, prediction_rows


# The workflow uses the same handlers under each dispatcher. D is the shared control.
RUNNABLE = frozenset(MATRIX) - {'H-mini-adapter'}
FROZEN_MODEL = "CS/DeepSeek-V4-Flash-FP8"
FROZEN_RUNNER = "agent-harness-runner:pytest-7490-frozen"
FROZEN_TOKENIZER_SHA256 = "8f9f37ca37fdc4f5fd36d5cf4d3b0e8392edb4e894fd10cc0d70b4957c8633cf"


def digest(value):
    return hashlib.sha256(value).hexdigest()


def wave(blob, split, arms, ids, tier):
    study = plan(blob)
    manifest = json.loads(blob)
    verified = manifest.get('dataset') == VERIFIED
    tasks = {task['instance_id']: task for task in manifest['tasks'] if task['split'] == split}
    if set(ids) - tasks.keys() or set(arms) - RUNNABLE - {'J-iterative'} or not 1 <= len(arms) <= 8:
        raise ValueError('Wave includes an unsupported arm or task')
    if len(set(ids)) != len(ids) or len(set(arms)) != len(arms) or not ids:
        raise ValueError('Wave needs unique tasks and arms')
    cells = []
    calls, tokens = {'tight': (5, 18000), 'standard': (8, 30000)}[tier]
    for task in sorted(ids):
        if not re.fullmatch(r'[A-Za-z0-9_.-]{1,100}', task) or SECURITY_TERMS.search(tasks[task]['problem_statement']):
            raise ValueError('Task is outside the approved coding study')
        for arm in sorted(arms):
            settings = study['arms']['D' if arm == 'J-iterative' else arm]
            cells.append({'mode': 'live', 'study': 'effectiveness-verified' if verified else 'effectiveness-lite',
                          'split': split, 'task_id': task, 'arm': arm,
                          'repeat': 1, 'tier': tier, **settings, 'retrieval_rounds': 2 if arm == 'J-iterative' else 1,
                          'tool_calls': 24, 'seconds': 180, 'model_calls': calls, 'tokens': tokens})
    cost = {'calls': len(cells)*calls, 'tokens': len(cells)*tokens}
    if cost['calls'] > 100 or cost['tokens'] > 200000:
        raise ValueError('Split the wave into smaller paired units for the shared provider budget')
    return {'manifest_sha256': study['manifest_sha256'], 'dataset_revision': study['dataset_revision'],
            'split': split, 'tier': tier, 'cells': cells, 'budget': cost}, tasks


def predictions(store, tasks, output):
    rows = store.rows()
    for arm in sorted({cell['arm'] for cell in store.manifest['cells']}):
        by_task = {}
        for row in rows:
            result = row['result'] or {}
            if row['cell']['arm'] != arm or row['status'] != 'succeeded' or row['attempt'] != 1:
                continue
            task = row['cell']['task_id']
            raw = (output / 'work' / row['run_id'] / 'change.patch').read_bytes()
            if digest(raw) != result['patch_sha256']:
                raise ValueError('Cached patch digest differs from its receipt')
            by_task.setdefault(task, raw)
        _atomic(output / f'{arm}.predictions.jsonl',
                ''.join(json.dumps(item)+'\n' for item in prediction_rows(tasks.values(), by_task, arm)))


def execute(study, tasks, output, generate, retry=False):
    """Create one durable attempt per frozen cell. Recovery never implicitly resends."""
    store = ExperimentStore(output, study)
    with store:
        previous = {row['cell']['task_id'] + ':' + row['cell']['arm']: row['status'] for row in store.rows()}
        for cell in study['cells']:
            key = cell['task_id'] + ':' + cell['arm']
            if key in previous and (previous[key] == 'succeeded' or not retry):
                continue
            run_id = store.begin(cell)
            started = time.perf_counter()
            try:
                result = generate(cell, tasks[cell['task_id']], run_id, store)
            except Exception as exc:
                result = {'completed': False, 'status': 'timeout' if isinstance(exc, TimeoutError) else 'failed',
                          'reason': type(exc).__name__}
            store.finish(run_id, result | {'elapsed_ms': round((time.perf_counter()-started)*1000, 3)})
        store.export()
        predictions(store, tasks, output)


def load_frozen_tokenizer(path):
    from tokenizers import Tokenizer

    if path.stat().st_size > 32 * 1024**2 or digest(path.read_bytes()) != FROZEN_TOKENIZER_SHA256:
        raise ValueError('The pinned DeepSeek tokenizer digest did not match')
    tokenizer = Tokenizer.from_file(str(path))
    return lambda text: len(tokenizer.encode(text, add_special_tokens=False).ids)


def live_generator(study, profiles, output, image, *, tokenizer=None, runtime=None):
    from app.config import get_settings
    from evaluation.phase6_budget import ProviderBudget
    from harness.repository_profiles import Profile, RepositoryRunRequest
    from harness.repository_sandbox import RepositoryDocker
    from harness.repository_workflow import model_for, run_repository

    settings = get_settings()
    roles = (settings.design_model, settings.code_model, settings.test_model)
    if not settings.has_openai_key or not roles[0] or len(set(roles)) != 1:
        raise ValueError('Live paired study requires one configured model for all roles')
    encoder = None
    if tokenizer is not None:
        if roles[0] != FROZEN_MODEL or not settings.openai_base_url:
            raise ValueError('The pinned tokenizer requires the frozen school chat model')
        encoder = load_frozen_tokenizer(tokenizer)
        study['tokenizer_sha256'] = FROZEN_TOKENIZER_SHA256
    private_shm = image == FROZEN_RUNNER
    backend = RepositoryDocker(image=image, private_shm=private_shm, runtime=runtime)
    study['runner_image_id'] = backend.probe()
    if runtime is not None:
        study['runner_runtime'] = runtime
    if private_shm:
        study['sandbox_private_shm_bytes'] = 16 * 1024**2
    study['model'] = roles[0]
    study['endpoint_sha256'] = digest((settings.openai_base_url or 'default').encode())
    # This intentionally contains no evaluator knowledge. The official grader runs separately.
    sentinel = output / 'public-only-sentinel.py'
    allowed_events = {'model_call_started', 'model_call', 'provider_budget_denied', 'model_response_invalid',
                      'repository_tool_started', 'repository_tool_finished', 'route_terminal', 'external_retrieval',
                      'repository_diagnostic', 'repository_context_denied', 'repository_stopped'}
    budget = None
    normalized = {}
    checks = {}
    for cell in study['cells']:
        task = cell['task_id']
        if task in normalized:
            continue
        if task not in profiles:
            raise ValueError(f'Missing public-only profile for {task}')
        config = dict(profiles[task])
        public_check = config.pop('public_acceptance', None)
        if config.keys() - {'source', 'write_roots', 'test_selector', 'retrievalforge', 'skills_root', 'source_file_limit'}:
            raise ValueError('A profile contains unsupported or grader-only fields')
        source = Path(config['source']).resolve()
        if source.is_relative_to(output) or output.is_relative_to(source):
            raise ValueError('Source checkout and output must be separate')
        if public_check is not None:
            if not isinstance(public_check, dict) or public_check.keys() != {'path', 'sha256'}:
                raise ValueError('Bind public acceptance to a path and SHA-256')
            path = Path(public_check['path']).resolve(strict=True)
            if path.is_relative_to(source) or path.is_relative_to(output) or not path.is_file() or path.suffix != '.py':
                raise ValueError('Use a separate operator-authored Python acceptance file')
            with path.open('rb') as file:
                raw = file.read(24_001)
            if not raw or len(raw) > 24_000 or digest(raw) != public_check['sha256']:
                raise ValueError('The public acceptance file differs from its bounded SHA-256 binding')
            checks[task] = raw.decode('utf-8')
        normalized[task] = config

    def generate(cell, task, run_id, store):
        nonlocal budget
        if budget is None:
            budget = ProviderBudget(output / 'provider.sqlite', max_calls=study['budget']['calls'],
                                    max_tokens=study['budget']['tokens'], max_output_tokens=4096, input_encoder=encoder)
            budget.recover_interrupted()
        output.mkdir(exist_ok=True, parents=True)
        public_check = checks.get(cell['task_id'])
        acceptance = output / f"public-acceptance-{cell['task_id']}.py" if public_check else sentinel
        _atomic(acceptance, public_check or 'def test_can_execute_in_container():\n    assert True\n')
        config = normalized[cell['task_id']]
        binding = config.get('retrievalforge') if cell['retrieval'] != 'fts5' else None
        if cell['retrieval'] != 'fts5' and not binding:
            raise ValueError('Missing pinned retrieval snapshot for requested arm')
        if cell['skills'] and not config.get('skills_root'):
            raise ValueError('Missing pinned Skill root for requested arm')
        profile = Profile.model_validate(config | {'commit': task['base_commit'], 'issue': task['problem_statement'],
            'hidden': acceptance, 'require_baseline_rejection': public_check is not None,
            'require_approval': False, 'allow_model': True,
            'workflow_backend': cell['scheduler'], 'retrieval': 'fts5', 'retrievalforge':
            (binding | {'mode': cell['retrieval']} if binding else None), 'retrieval_rounds': cell['retrieval_rounds'],
            'skills_mode': 'selected' if cell['skills'] else 'off', 'repair_limit': 2 if cell['repair'] else 0,
            'model_call_limit': cell['model_calls'], 'model_token_limit': cell['tokens'],
            'tool_call_limit': cell['tool_calls'], 'wall_time_seconds': cell['seconds'],
            'container_runtime': runtime})
        event_counts = Counter()

        def emit(kind, data):
            event_counts[kind] += 1
            if kind in allowed_events:
                keys = {'ordinal', 'model', 'response_model', 'input_tokens', 'output_tokens', 'cached_input_tokens',
                        'duration_ms', 'estimated_cost_usd', 'error_class', 'reason', 'tool', 'status', 'snapshot',
                        'error', 'patch_reason', 'path', 'step', 'proposed_line', 'kind', 'stage', 'limit'}
                store.emit(run_id, kind, {key: data[key] for key in keys & data.keys()})

        deadline = time.perf_counter() + cell['seconds']
        model = model_for(profile, emit, deadline, ())
        model.ledger.global_budget, model.ledger.global_run_id = budget, run_id
        task_name = 'swe-verified' if cell['study'] == 'effectiveness-verified' else 'swe-lite'
        request = RepositoryRunRequest(task=task_name, engine='adaptive', require_approval=False)
        try:
            result = run_repository(request, profile, output / 'work' / run_id, emit, backend=backend,
                                    model=model, remaining_seconds=max(0.01, deadline-time.perf_counter()))
            receipt = {key: result[key] for key in ('completed', 'reason', 'patch_sha256') if key in result}
        except Exception as exc:
            receipt = {'completed': False, 'status': 'timeout' if isinstance(exc, TimeoutError) else 'failed',
                       'reason': type(exc).__name__}
        return receipt | {'tool_calls': event_counts['repository_tool_started'], 'model_usage': model.usage()}

    return generate


def analyze(study, attempts, reports, reference='D'):
    """Pair official outcomes using the frozen denominator and the first attempt."""
    from decimal import Decimal

    cells = study['cells']
    first = {(row['cell']['task_id'], row['cell']['arm']): row for row in attempts if row['attempt'] == 1}
    arms = {entry['arm'] for entry in cells}
    if set(reports) != arms or reference not in arms:
        raise ValueError('Need one official receipt per frozen arm, including the reference')
    results = {}
    for arm, grade in sorted(reports.items()):
        ids = {cell['task_id'] for cell in cells if cell['arm'] == arm}
        resolved = set(grade['resolved_ids'])
        errors = set(grade.get('error_ids', []))
        completed = set(grade.get('completed_ids', resolved))
        if (set(grade.get('task_ids', ids)) != ids or grade.get('arm', arm) != arm
                or grade.get('dataset_revision', study['dataset_revision']) != study['dataset_revision']
                or not resolved <= completed or (completed | errors) - ids or resolved & errors
                or ids != {cell['task_id'] for cell in cells if cell['arm'] == reference}):
            raise ValueError('Official receipt does not match the frozen paired wave')
        if any(first.get((task, arm), {}).get('status') != 'succeeded' for task in resolved):
            raise ValueError('Resolved IDs must correspond to successful first-attempt predictions')
        rows = [first[(task, arm)]['result'] or {} for task in ids if (task, arm) in first]
        latencies = sorted(row['elapsed_ms'] for row in rows if row.get('elapsed_ms') is not None)
        usages = [row.get('model_usage') or {} for row in rows]
        costs = [usage.get('estimated_cost_usd') for usage in usages]
        cost = sum(map(Decimal, costs)) if len(costs) == len(ids) and all(value is not None for value in costs) else None
        submitted = {task for task in ids if first.get((task, arm), {}).get('status') == 'succeeded'}
        outcomes = {
            'resolved': len(resolved),
            'graded_unresolved': len((completed & submitted) - resolved - errors),
            'grader_error': len(errors & submitted),
            'grader_incomplete': len(submitted - completed - errors),
            'no_prediction': len(ids - submitted),
        }
        deltas = [int(task in resolved)-int(task in reports[reference]['resolved_ids']) for task in sorted(ids)]
        rng = random.Random(64193)
        samples = sorted(sum(rng.choices(deltas, k=len(deltas)))/len(deltas) for _ in range(2000))
        results[arm] = {'denominator': len(ids), 'resolved': len(resolved), 'resolved_rate': len(resolved)/len(ids),
                        'grader_errors': len(errors), 'observed_attempts': len(rows),
                        'outcomes': outcomes,
                        'failures': dict(Counter(row.get('reason') or 'unknown' for row in rows if not row.get('completed'))),
                        'p50_ms': latencies[math.ceil(.5*len(latencies))-1] if latencies else None,
                        'p95_ms': latencies[math.ceil(.95*len(latencies))-1] if latencies else None,
                        'tool_calls_observed': sum(row.get('tool_calls') or 0 for row in rows),
                        'model_calls_observed': sum(usage.get('calls') or 0 for usage in usages),
                        'estimated_cost_usd': str(cost) if cost is not None else None,
                        'token_usage': {field: sum(usage[field] for usage in usages)
                                        if len(usages) == len(ids) and all(usage.get(field) is not None for usage in usages)
                                        else None for field in ('input_tokens', 'output_tokens')},
                        'cost_per_resolved_usd': str(cost/len(resolved)) if cost is not None and resolved else None,
                        'paired_delta': sum(deltas)/len(deltas), 'paired_ci_95': [samples[50], samples[1949]]}
    return results


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument('manifest', type=Path)
    cli.add_argument('output', type=Path)
    cli.add_argument('--split', choices=('development', 'holdout'), default='development')
    cli.add_argument('--arm', nargs='+', required=True)
    cli.add_argument('--ids', nargs='+', required=True)
    cli.add_argument('--tier', choices=('tight', 'standard'), default='standard')
    cli.add_argument('--profiles', type=Path)
    cli.add_argument('--tokenizer', type=Path, help='Pinned local tokenizer JSON for the frozen school model')
    cli.add_argument('--image', default='agent-harness-runner:local')
    cli.add_argument('--runtime', choices=('runc', 'runsc'), help='Require a configured Docker runtime')
    cli.add_argument('--execute-authorized', action='store_true')
    cli.add_argument('--retry', action='store_true')
    cli.add_argument('--receipts', type=Path, help='Official scorer JSON directory by arm')
    cli.add_argument('--runs', type=Path, help='JSONL exported by the durable wave store')
    cli.add_argument('--reference', default='D')
    args = cli.parse_args()
    planned, tasks = wave(args.manifest.read_bytes(), args.split, args.arm, args.ids, args.tier)
    if args.receipts or args.runs:
        if not args.receipts or not args.runs or args.execute_authorized:
            cli.error('Analysis requires both --receipts and --runs without live execution')
        reports = {entry.stem: json.loads(entry.read_text(encoding='utf8')) for entry in args.receipts.glob('*.json')}
        rows = [json.loads(line) for line in args.runs.read_text(encoding='utf8').splitlines()]
        if any(row['cell'] not in planned['cells'] for row in rows):
            cli.error('Cached attempts do not match the frozen cells')
        args.output.write_text(json.dumps(analyze(planned, rows, reports, args.reference), indent=2)+'\n', encoding='utf8')
        return
    if not args.execute_authorized:
        args.output.write_text(json.dumps(planned | {'provider_requests': 0}, indent=2)+'\n', encoding='utf8')
        return
    if args.profiles is None:
        cli.error('An explicitly authorized wave needs --profiles')
    output = args.output.resolve()
    blob = args.profiles.read_bytes()
    planned['profiles_sha256'] = digest(blob)
    generator = live_generator(planned, json.loads(blob), output, args.image,
                               tokenizer=args.tokenizer, runtime=args.runtime)
    execute(planned, tasks, output, generator, retry=args.retry)


if __name__ == '__main__':
    main()
