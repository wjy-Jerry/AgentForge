"""Measure paired native and LangGraph dispatch with identical deterministic operations."""
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
import json
import math
from pathlib import Path
import resource
import statistics
import tempfile
import time

from harness.runtime_store import SQLiteCheckpointStore, encode
from harness.workflow_backend import run_workflow


def experiment(backend, workers, count, checkpoint, recovery):
    with tempfile.TemporaryDirectory(prefix='af-runtime-benchmark-') as temp:
        store = SQLiteCheckpointStore(Path(temp)) if checkpoint else None

        def run(number):
            run_id = str(number)
            state = {'i': 0, 'value': 7, 'observations': []}
            io_ns = saved_bytes = serialization_ns = resume_ns = 0

            def operation():
                nonlocal io_ns, saved_bytes, serialization_ns
                state['i'] += 1
                state['value'] = (state['value'] * 61 + 5) % 8039
                state['observations'].append(state['value'])
                phase = 'pause' if recovery and state['i'] == 12 else 'done' if state['i'] == 24 else 'run'
                if store:
                    begin = time.perf_counter_ns()
                    saved_bytes += len(encode(state).encode())
                    serialization_ns += time.perf_counter_ns() - begin
                    begin = time.perf_counter_ns()
                    store.save(run_id, state, [('phase_completed', {'phase': phase})])
                    io_ns += time.perf_counter_ns() - begin
                return {'phase': phase}

            operations = {'run': operation}
            start = time.perf_counter_ns()
            phase = run_workflow(operations, 'run', terminal={'pause', 'done'}, guard=lambda: None, backend=backend)
            if phase == 'pause':
                begin = time.perf_counter_ns()
                state = store.load(run_id)
                resume_ns = time.perf_counter_ns() - begin
                phase = run_workflow(operations, 'run', terminal={'done'}, guard=lambda: None, backend=backend)
            elapsed_ns = time.perf_counter_ns() - start
            assert phase == 'done' and state['i'] == 24
            return {'elapsed_ns': elapsed_ns, 'checkpoint_save_inclusive_ns': io_ns,
                    'separate_encode_probe_ns': serialization_ns, 'checkpoint_payload_bytes': saved_bytes,
                    'resume_load_ns': resume_ns, 'result': state['value']}

        start, cpu = time.perf_counter(), time.process_time()
        with ThreadPoolExecutor(max_workers=workers) as pool:
            rows = list(pool.map(run, range(count)))
        elapsed = time.perf_counter() - start
        return {'backend': backend, 'workers': workers, 'checkpoint': checkpoint, 'resume': recovery,
                'total_seconds': elapsed, 'qps': count/elapsed, 'cpu_seconds': time.process_time()-cpu,
                'process_peak_rss_linux_kib': resource.getrusage(resource.RUSAGE_SELF).ru_maxrss, 'attempts': rows}


def summarize(repeats):
    output = []
    for key in dict.fromkeys((row['backend'], row['workers'], row['checkpoint'], row['resume']) for row in repeats):
        groups = [row for row in repeats if (row['backend'], row['workers'], row['checkpoint'], row['resume']) == key]
        rows = [request for group in groups for request in group['attempts']]
        elapsed = sorted(request['elapsed_ns']/1e6 for request in rows)
        percentile = lambda fraction: elapsed[math.ceil(fraction*len(elapsed))-1]
        output.append({'backend': key[0], 'workers': key[1], 'checkpoint': key[2], 'resume': key[3], 'runs': len(rows),
                       'p50_ms': percentile(.5), 'p95_ms': percentile(.95), 'p99_ms': percentile(.99),
                       'median_qps_per_repeat': statistics.median(row['qps'] for row in groups),
                       'median_checkpoint_ms': statistics.median(row['checkpoint_save_inclusive_ns']/1e6 for row in rows),
                       'median_serialization_probe_ms': statistics.median(row['separate_encode_probe_ns']/1e6 for row in rows),
                       'median_resume_load_ms': statistics.median(row['resume_load_ns']/1e6 for row in rows)})
    return output


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument('output', type=Path)
    cli.add_argument('--runs', default=20, type=int)
    cli.add_argument('--repeats', default=3, type=int)
    args = cli.parse_args()
    if min(args.runs, args.repeats) < 1:
        cli.error('Positive run and repeat counts required')
    for engine in ('native', 'langgraph'):
        experiment(engine, 1, 2, False, False)
    rows = []
    for repeat in range(args.repeats):
        for workers, checkpoint, recovery in [(1, False, False), (1, True, False), (4, True, False), (1, True, True)]:
            order = ('native', 'langgraph') if repeat % 2 == 0 else ('langgraph', 'native')
            for engine in order:
                rows.append(experiment(engine, workers, args.runs, checkpoint, recovery) | {'repeat': repeat})
    outcomes = {request['result'] for row in rows for request in row['attempts']}
    if len(outcomes) != 1:
        raise ValueError('Backends produced different results')
    args.output.write_text(json.dumps({'steps': 24, 'warmup_excluded': True, 'provider_calls': 0,
                                       'wall_outside_pool_includes_queue': True, 'resume_kind': 'checkpoint_reopen',
                                       'summary': summarize(rows), 'repeats': rows}, indent=2)+'\n', encoding='utf-8')


if __name__ == '__main__':
    main()
