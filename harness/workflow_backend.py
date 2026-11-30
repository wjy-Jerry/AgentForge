"""Business-independent dispatch for a bounded workflow of named transitions."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Literal, TypedDict


Backend = Literal['native', 'langgraph']


class WorkflowLimit(RuntimeError):
    pass


class Cursor(TypedDict):
    phase: str


def run_workflow(operations: Mapping[str, Callable[[], Cursor]], initial: str, *, terminal: set[str],
                 guard: Callable[[], object], backend: Backend = 'native', max_steps: int = 80) -> str:
    """Run identical operations in either scheduler. Operations own durable business state."""
    if max_steps < 1 or terminal.intersection(operations):
        raise ValueError('Invalid workflow definition')

    def validate(phase):
        if phase not in operations and phase not in terminal:
            raise ValueError(f'Unknown phase: {phase}')
        return phase

    count = 0

    def step(phase):
        nonlocal count
        guard()
        if count == max_steps:
            raise WorkflowLimit('Workflow step limit reached')
        count += 1
        return validate(operations[phase]()['phase'])

    phase = validate(initial)
    if backend == 'native':
        while phase not in terminal:
            phase = step(phase)
        return phase
    if backend != 'langgraph':
        raise ValueError('Unknown workflow backend')
    if phase in terminal:
        return phase

    from langgraph.graph import END, START, StateGraph

    graph = StateGraph(Cursor)

    def make_node(name):
        def node(_cursor):
            return {'phase': step(name)}

        return node

    def dispatch(cursor):
        return cursor['phase'] if cursor['phase'] in operations else END

    edges = {name: name for name in operations} | {END: END}
    for name in operations:
        graph.add_node(name, make_node(name))
        graph.add_conditional_edges(name, dispatch, edges)
    graph.add_conditional_edges(START, dispatch, edges)
    return graph.compile().invoke({'phase': phase}, config={'recursion_limit': max_steps + 2})['phase']
