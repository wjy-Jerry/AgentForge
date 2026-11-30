"""Run an offline, non-repository example of the standard-library SDK."""
import argparse
import json
from pathlib import Path

from harness.runtime_store import SQLiteCheckpointStore
from harness.sdk import Final, ModelReply, NativeRuntime, Tool, ToolCall


class ArithmeticFixture:
    """Deterministic controller for the example only. It makes no provider calls."""

    def count_input(self, messages, tools):
        return 1  # The fixture declares one simulated token per decision.

    def respond(self, messages, tools, *, max_output_tokens, timeout):
        if messages[-1]['role'] == 'tool':
            return ModelReply(Final(messages[-1]['result']), 1, 1)
        values = [int(value) for value in messages[0]['text'].split()]
        return ModelReply(ToolCall('sum_values', {'values': values}), 1, 1)


def validate_sum(arguments):
    values = arguments.get('values')
    if (set(arguments) != {'values'} or not isinstance(values, list) or not 1 <= len(values) <= 100
            or any(type(value) is not int or abs(value) > 1_000_000 for value in values)):
        raise ValueError('Expected a bounded list of integers')
    return {'values': values}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state', type=Path, required=True)
    parser.add_argument('--run', default='offline-arithmetic')
    parser.add_argument('values', type=int, nargs='+')
    args = parser.parse_args()
    store = SQLiteCheckpointStore(args.state)
    runtime = NativeRuntime(ArithmeticFixture(), {'sum_values': Tool(validate_sum, lambda data, _: sum(data['values']))},
                            store, version='offline-arithmetic/1', verifier=lambda value: type(value) is int)
    state = runtime.run(args.run, ' '.join(map(str, args.values)))
    print(json.dumps({'status': state['status'], 'result': state.get('result'), 'simulated_model_calls': state['model_calls'],
                      'tool_calls': state['tool_calls'], 'provider_requests': 0,
                      'events': [kind for _, kind, _ in store.events(args.run)]}, indent=2))
    return 0 if state['status'] == 'succeeded' else 1


if __name__ == '__main__':
    raise SystemExit(main())
