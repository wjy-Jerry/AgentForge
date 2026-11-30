from threading import Barrier, Event
from time import monotonic
import unittest

from harness.dag import RetryRead, Task, run_dag


class NativeDAGTests(unittest.TestCase):
    def test_parallel_reads_order_then_serial_write_and_replan(self):
        barrier = Barrier(2, timeout=3)
        run_log = []

        def read(context):
            barrier.wait()
            return 2

        def write(context):
            return sum(context.dependencies.values())

        tasks = [Task('b', 'one', read), Task('a', 'one', read),
                 Task('c', 'one', write, after=('a', 'b'), writes=('output/one',))]
        output = run_dag(tasks, workers=2, on_result=lambda name, result: run_log.append(name))
        self.assertEqual(run_log, ['a', 'b', 'c'])
        self.assertEqual(output['c'].value, 4)
        changed = tasks[:2] + [Task('c', 'two', lambda ctx: write(ctx) + 1, after=('a', 'b'), writes=('output/one',))]
        new = run_dag(changed, workers=1, previous=output)
        self.assertIs(new['a'], output['a'])
        self.assertEqual(new['c'].value, 5)

    def test_retries_and_failure_dependencies(self):
        count = 0

        def retry(_):
            nonlocal count
            count += 1
            raise RetryRead('private details')

        result = run_dag([Task('x', '1', retry, retries=1), Task('y', '1', lambda _: 42, after=('x',))])
        self.assertEqual(count, 2)
        self.assertEqual(result['x'].failure, 'retry_limit')
        self.assertEqual(result['y'].status, 'blocked')

    def test_invalid_dependency_and_writes_fail_before_execution(self):
        def fail(_):
            self.fail('Invalid plan ran')

        for tasks in ([Task('a', '1', fail, after=('a',))],
                      [Task('a', '1', fail, after=('missing',))],
                      [Task('a', '1', fail, writes=('A',)), Task('b', '1', fail, writes=('a/b',))],
                      [Task('a', '1', fail, writes=('a/../b',))],
                      [Task('a', '1', fail, writes=('a',), retries=1)]):
            with self.assertRaises(ValueError):
                run_dag(tasks)

    def test_cancelled_prevents_the_next_wave(self):
        cancel = Event()
        first = Task('a', '1', lambda ctx: ctx.cancellation.set())
        second = Task('b', '1', lambda _: self.fail('cancelled task ran'), after=('a',))
        self.assertEqual(run_dag([first, second], cancellation=cancel)['b'].status, 'cancelled')
        self.assertEqual(run_dag([first, second], deadline=monotonic()-1)['a'].status, 'cancelled')

    def test_previous_failed_write_requires_reconciliation_even_after_replan(self):
        def write(_):
            raise OSError('effect unknown')

        results = run_dag([Task('write', 'one', write, writes=('artifact',))])
        replan = [Task('write', 'two', lambda _: self.fail('write replayed'), writes=('artifact',))]
        restored = run_dag(replan, previous=results)
        self.assertEqual(restored['write'].failure, 'write_reconciliation_required')
