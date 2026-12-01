"""Bounded native scheduling for declared read and write tasks."""
from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass
from threading import Event
from time import monotonic
from types import MappingProxyType
from typing import Any, Literal


class RetryRead(RuntimeError):
    """A task can explicitly request a safe retry for a transient read failure."""


@dataclass(frozen=True)
class TaskContext:
    dependencies: Mapping[str, Any]
    cancellation: Event
    deadline: float | None

    def cancelled(self):
        return self.cancellation.is_set() or (self.deadline is not None and monotonic() >= self.deadline)


@dataclass(frozen=True)
class Task:
    id: str
    revision: str
    run: Callable[[TaskContext], Any]
    after: tuple[str, ...] = ()
    writes: tuple[str, ...] = ()
    retries: int = 0


@dataclass(frozen=True)
class TaskResult:
    lineage: str
    status: Literal['completed', 'failed', 'blocked', 'cancelled']
    value: Any = None
    attempts: int = 0
    failure: str | None = None


def _write_path(path):
    parts = path.split('/')
    if any(part in {'', '.', '..'} or '\\' in part or ':' in part for part in parts):
        raise ValueError('Writes must use scoped relative resource names')
    return tuple(part.casefold() for part in parts)


def _plan(tasks):
    by_id = {task.id: task for task in tasks}
    if len(tasks) != len(by_id) or len(tasks) > 128:
        raise ValueError('Expected at most 128 uniquely named tasks')
    writes = {}
    for task in tasks:
        if not task.id or not task.revision or not 0 <= task.retries <= 3:
            raise ValueError('Invalid task identity or retry limit')
        if task.writes and task.retries:
            raise ValueError('Write tasks cannot request retries')
        if set(task.after) - by_id.keys() or len(set(task.after)) != len(task.after):
            raise ValueError('Unknown or duplicate dependency')
        writes[task.id] = tuple(_write_path(path) for path in task.writes)
    levels, lineage, ancestors = [], {}, {}
    pending = set(by_id)
    while pending:
        ready = sorted(name for name in pending if set(by_id[name].after) <= lineage.keys())
        if not ready:
            raise ValueError('Dependency cycle')
        for name in ready:
            task = by_id[name]
            parents = sorted(task.after)
            ancestors[name] = set(parents).union(*(ancestors[parent] for parent in parents))
            identity = [name, task.revision, writes[name], task.retries, [(p, lineage[p]) for p in parents]]
            lineage[name] = hashlib.sha256(json.dumps(identity, separators=(',', ':')).encode()).hexdigest()
        levels.append(ready)
        pending.difference_update(ready)
    for name, paths in writes.items():
        for other, other_paths in writes.items():
            if name >= other or name in ancestors[other] or other in ancestors[name]:
                continue
            for left in paths:
                for right in other_paths:
                    size = min(len(left), len(right))
                    if left[:size] == right[:size]:
                        raise ValueError(f'Unordered write conflict between {name} and {other}')
    return by_id, levels, lineage


def _execute(task, context, lineage):
    for attempt in range(1, task.retries + 2):
        if context.cancelled():
            return TaskResult(lineage, 'cancelled', attempts=attempt-1)
        try:
            value = task.run(context)
        except RetryRead:
            if attempt > task.retries:
                return TaskResult(lineage, 'failed', attempts=attempt, failure='retry_limit')
        except Exception as exc:
            return TaskResult(lineage, 'failed', attempts=attempt, failure=type(exc).__name__)
        else:
            return TaskResult(lineage, 'completed', value, attempt)
    raise AssertionError('Unreachable retry bound')


def run_dag(tasks: Sequence[Task], *, workers: int = 4, previous: Mapping[str, TaskResult] | None = None,
            cancellation: Event | None = None, deadline: float | None = None,
            on_result: Callable[[str, TaskResult], None] | None = None,
            strategy: Literal['levels', 'ready'] = 'levels', on_write_started=None) -> dict[str, TaskResult]:
    """Run bounded parallel reads and serialized writes, with explicit checkpoint ownership."""
    if not 1 <= workers <= 32:
        raise ValueError('Expected between 1 and 32 workers')
    if strategy not in ('levels', 'ready'):
        raise ValueError('Unknown DAG scheduling strategy')
    by_id, levels, lineage = _plan(tasks)
    previous = previous or {}
    cancellation = cancellation or Event()
    output = {}

    def record(name, result):
        output[name] = result
        if on_result is not None:
            on_result(name, result)

    def prepare(name):
        parent_results = {parent: output[parent] for parent in by_id[name].after}
        context = TaskContext(MappingProxyType({parent: result.value for parent, result in parent_results.items()}),
                              cancellation, deadline)
        old = previous.get(name)
        if old is not None and by_id[name].writes and old.status == 'failed' and old.attempts:
            return TaskResult(lineage[name], 'failed', attempts=old.attempts, failure='write_reconciliation_required')
        if context.cancelled():
            return TaskResult(lineage[name], 'cancelled')
        if any(result.status != 'completed' for result in parent_results.values()):
            return TaskResult(lineage[name], 'blocked')
        if old is not None and old.status == 'completed' and old.lineage == lineage[name]:
            return old
        return context

    def execute_write(name, context):
        if on_write_started is not None and not context.cancelled():
            on_write_started(name, lineage[name])
        return _execute(by_id[name], context, lineage[name])

    with ThreadPoolExecutor(max_workers=workers) as pool:
        if strategy == 'ready':
            _run_ready(by_id, levels, lineage, workers, pool, output, prepare, record, execute_write)
            return {name: output[name] for level in levels for name in level}
        for level in levels:
            ready = {}
            results = {}
            for name in level:
                item = prepare(name)
                if isinstance(item, TaskResult):
                    results[name] = item
                else:
                    ready[name] = item
            reads = {name: pool.submit(_execute, by_id[name], context, lineage[name])
                     for name, context in ready.items() if not by_id[name].writes}
            results.update({name: future.result() for name, future in reads.items()})
            for name in level:
                if name not in results:
                    results[name] = execute_write(name, ready[name])
                record(name, results[name])
    return output


def _run_ready(tasks, levels, lineage, workers, pool, output, prepare, record, execute_write):
    priority = dict.fromkeys(tasks, 1)
    for level in reversed(levels):
        for name in level:
            for parent in tasks[name].after:
                priority[parent] = max(priority[parent], priority[name] + 1)
    waiting, running = set(tasks), {}
    while waiting or running:
        ready = sorted((name for name in waiting if set(tasks[name].after) <= output.keys()),
                       key=lambda name: (-priority[name], name))
        for name in ready:
            item = prepare(name)
            if isinstance(item, TaskResult):
                record(name, item)
            elif tasks[name].writes:
                if running:
                    break  # Drain in-flight reads before admitting an exclusive writer.
                record(name, execute_write(name, item))
            elif len(running) < workers:
                running[pool.submit(_execute, tasks[name], item, lineage[name])] = name
            else:
                break
            waiting.remove(name)
        if running:
            done, _ = wait(running, return_when=FIRST_COMPLETED)
            for future in sorted(done, key=running.__getitem__):
                record(running.pop(future), future.result())
