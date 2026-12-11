"""Compare recorded metadata and replay scrubbed provider responses offline."""
from collections import Counter, deque
import hashlib

from harness.runtime_store import encode


def classify(events):
    counts = Counter()
    terminal = None
    for _, kind, data in events:
        if kind in {'tool_failed', 'decision_failed', 'run_completed', 'budget_exhausted'}:
            reason = data.get('reason') or data.get('error') or data.get('budget') or kind
            counts[reason] += 1
        elif kind == 'repository_tool_finished' and data.get('error'):
            counts[data.get('patch_reason') or data['error']] += 1
        elif kind == 'repository_diagnostic':
            counts[data['kind']] += 1
        elif kind == 'model_response_invalid':
            counts['model_response_invalid'] += 1
        if kind == 'run_completed':
            terminal = data.get('status')
    return {'outcome': terminal, 'diagnoses': dict(counts)}


def compare(before, after):
    old, new = classify(before), classify(after)
    return {'before': old, 'after': new, 'outcome_changed': old['outcome'] != new['outcome'],
            'new_failure_classes': sorted(set(new['diagnoses']) - set(old['diagnoses']))}


class RecordedTransport:
    """A local FunctionModel transport with no production connector."""
    def __init__(self, responses):
        self.responses = deque(responses)

    def __call__(self, request, timeout):
        if timeout <= 0 or not self.responses:
            raise ValueError('No recorded response for this replay')
        expected, body = self.responses[0]
        if hashlib.sha256(encode(request).encode()).hexdigest() != expected:
            raise ValueError('Recorded response does not match replay request')
        self.responses.popleft()
        return body
