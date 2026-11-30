"""Bounded native scheduling for declared read and write tasks."""
from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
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
            on_result: Callable[[str, TaskResult], None] | None = None) -> dict[str, TaskResult]:
    """Run bounded parallel reads and serialized writes, with explicit checkpoint ownership."""
    if not 1 <= workers <= 32:
        raise ValueError('Expected between 1 and 32 workers')
    by_id, levels, lineage = _plan(tasks)
    previous = previous or {}
    cancellation = cancellation or Event()
    output = {}

    def record(name, result):
        output[name] = result
        if on_result is not None:
            on_result(name, result)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for level in levels:
            ready = {}
            results = {}
            for name in level:
                parent_results = {parent: output[parent] for parent in by_id[name].after}
                context = TaskContext(MappingProxyType({parent: result.value for parent, result in parent_results.items()}),
                                      cancellation, deadline)
                old = previous.get(name)
                if context.cancelled():
                    results[name] = TaskResult(lineage[name], 'cancelled')
                elif any(result.status != 'completed' for result in parent_results.values()):
                    results[name] = TaskResult(lineage[name], 'blocked')
                elif old is not None and by_id[name].writes and old.status == 'failed' and old.attempts:
                    results[name] = TaskResult(lineage[name], 'failed', attempts=old.attempts,
                                               failure='write_reconciliation_required')
                elif old is not None and old.status == 'completed' and old.lineage == lineage[name]:
                    results[name] = old
                else:
                    ready[name] = context
            reads = {name: pool.submit(_execute, by_id[name], context, lineage[name])
                     for name, context in ready.items() if not by_id[name].writes}
            results.update({name: future.result() for name, future in reads.items()})
            for name in level:
                if name not in results:
                    results[name] = _execute(by_id[name], ready[name], lineage[name])
                record(name, results[name])
    return output
