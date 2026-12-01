"""Collect raw scheduler and SQLite timing on fixed, entirely local workloads."""
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time

from harness.dag import Task, run_dag
from harness.runtime_store import SQLiteCheckpointStore
from harness.skills import SkillCatalog
from harness.context_budget import ContextItem, pack_context


CASES = {'locate-code': 'locate definition symbol', 'upgrade-dependency': 'upgrade compatibility dependency',
         'repair-with-tests': 'repair failing regression', 'analyze-repository': 'inspect module architecture',
         'review-safety': 'audit credentials validation'}


def schedulers():
    def workload(duration):
        def run(_):
            time.sleep(duration)
            return duration
        return run

    tasks = [Task('unrelated', '1', workload(.050)), Task('start', '1', workload(.005)),
             Task('part1', '1', workload(.022), after=('start',)),
             Task('part2', '1', workload(.022), after=('part1',))]
    rows = []
    for attempt in range(12):
        for mode in (('levels', 'ready') if attempt % 2 == 0 else ('ready', 'levels')):
            started = time.perf_counter_ns()
            result = run_dag(tasks, strategy=mode, workers=2)
            rows.append({'attempt': attempt, 'strategy': mode, 'elapsed_ns': time.perf_counter_ns()-started,
                         'completed': sum(value.status == 'completed' for value in result.values())})
    return rows


def sqlite(rows=30):
    result = []
    for workers in (1, 4):
        with TemporaryDirectory() as root:
            store = SQLiteCheckpointStore(Path(root))
            start = time.perf_counter_ns()

            def save(index):
                entered = time.perf_counter_ns()
                report = {'workers': workers, 'row': index, 'executor_queue_ns': entered-start}
                store.save(str(index), {'text': 'a'*2048}, [('test', {'complete': True})], timings=report)
                report['elapsed_ns'] = time.perf_counter_ns()-entered
                return report

            with ThreadPoolExecutor(max_workers=workers) as pool:
                result.extend(pool.map(save, range(rows)))
    return result


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    catalog = SkillCatalog(Path(__file__).resolve().parents[1] / 'agent_skills')
    skills = []
    for label, task in CASES.items():
        for arm in ('off', 'all', 'selected'):
            packed = pack_context([ContextItem('task', task, pinned=True), *catalog.context_items(task, arm)], 4096)
            skills.append({'task': label, 'arm': arm, 'matched': f'skill_{label}' in packed.payload,
                           'units': packed.report['estimated_tokens'], 'task_completion': None})
    result = {'scheduler': schedulers(), 'sqlite': sqlite(), 'skills': skills, 'provider_calls': 0}
    args.output.write_text(json.dumps(result, indent=2)+'\n', encoding='utf8')


if __name__ == '__main__':
    main()
