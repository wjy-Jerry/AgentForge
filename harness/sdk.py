"""Native tool-calling runtime with no model SDK or workflow framework dependency."""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from contextlib import nullcontext
from dataclasses import asdict, dataclass
import hashlib
import json
import math
import re
import time
from typing import Literal, NotRequired, Protocol, TypedDict

from harness.runtime_store import encode


@dataclass(frozen=True)
class ToolCall:
    name: str
    arguments: dict
    call_id: str | None = None


@dataclass(frozen=True)
class Final:
    value: object


@dataclass(frozen=True)
class ModelReply:
    action: ToolCall | tuple[ToolCall, ...] | Final
    input_tokens: int
    output_tokens: int


class ModelProvider(Protocol):
    def count_input(self, messages: Sequence[Mapping], tools: Sequence[Mapping]) -> int: ...

    def respond(self, messages: Sequence[Mapping], tools: Sequence[Mapping], *, max_output_tokens: int,
                timeout: float) -> ModelReply: ...


class ContextProvider(Protocol):
    def __call__(self, task: str, *, timeout: float) -> Sequence[Mapping]: ...


class Verifier(Protocol):
    def __call__(self, result: object) -> bool: ...


class ArtifactStore(Protocol):
    def put(self, content: bytes) -> str: ...

    def read(self, digest: str) -> bytes: ...


class RuntimeState(TypedDict):
    status: str
    fingerprint: str
    expires: float
    messages: list[dict]
    steps: int
    model_calls: int
    tool_calls: int
    tokens: int
    action: dict | None
    pending: dict | None
    reason: NotRequired[str]
    result: NotRequired[object]
    artifact: NotRequired[str]
    final_answer: NotRequired[object]
    queued: NotRequired[list[dict]]


RuntimeEvent = tuple[str, dict]


class CheckpointStore(Protocol):
    def claim(self, run_id: str) -> AbstractContextManager: ...

    def load(self, run_id: str) -> RuntimeState | None: ...

    def save(self, run_id: str, state: RuntimeState, events: Sequence[RuntimeEvent]) -> None: ...


@dataclass(frozen=True)
class Invocation:
    id: str
    timeout: float


@dataclass(frozen=True)
class Tool:
    validate: Callable[[dict], dict]
    invoke: Callable[[dict, Invocation], object]
    effect: Literal['read', 'write'] = 'read'
    description: str = ''
    input_schema: dict | None = None


ToolRegistry = Mapping[str, Tool]


class RetryableRead(RuntimeError):
    """Operator tools may use this for a known transient read error."""


class CheckpointFailure(RuntimeError):
    """The last durable state must be reopened before execution can continue."""


@dataclass(frozen=True)
class ExecutionPolicy:
    model_calls: int = 8
    tool_calls: int = 8
    steps: int = 16
    total_tokens: int = 4096
    output_tokens: int = 256
    wall_seconds: float = 60
    payload_bytes: int = 32_768
    read_retries: int = 1

    def __post_init__(self):
        counters = (self.steps, self.model_calls, self.total_tokens, self.output_tokens, self.payload_bytes)
        if (any(type(n) is not int or n < 1 for n in counters)
                or any(type(n) is not int or n < 0 for n in (self.tool_calls, self.read_retries))
                or not math.isfinite(self.wall_seconds) or self.wall_seconds <= 0):
            raise ValueError('Invalid execution policy')


class NativeRuntime:
    """Execute validated model decisions and require approval for each write."""

    def __init__(self, model: ModelProvider, tools: ToolRegistry, checkpoint: CheckpointStore, *,
                 version: str, policy: ExecutionPolicy = ExecutionPolicy(),
                 verifier: Verifier | None = None, context: ContextProvider | None = None,
                 artifacts: ArtifactStore | None = None, trace=None):
        if not version or any(not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,63}', n) or tool.effect not in ('read', 'write')
                              for n, tool in tools.items()):
            raise ValueError('Invalid runtime version or tool registration')
        self.model, self.tools, self.checkpoint = model, dict(tools), checkpoint
        self.version, self.policy, self.verifier = version, policy, verifier
        self.context, self.artifacts = context, artifacts
        self.trace = trace
        self.tool_specs = encode([{'name': name, 'effect': tool.effect, 'description': tool.description,
                                   'input_schema': tool.input_schema or {'type': 'object'}}
                                  for name, tool in sorted(self.tools.items())])

    def _payload(self, value):
        value_json = encode(value)
        if len(value_json.encode()) > self.policy.payload_bytes:
            raise ValueError('Payload exceeds policy')
        return json.loads(value_json)

    def run(self, run_id: str, task: str, *, approval: tuple[str, bool] | None = None,
            cancelled: Callable[[], bool] = lambda: False) -> RuntimeState:
        if not run_id or len(run_id) > 128 or not isinstance(task, str) or not task:
            raise ValueError('Invalid run ID or task')
        self._payload(task)
        signature = [self.version, task, asdict(self.policy), self.tool_specs]
        if self.context is not None or self.artifacts is not None:
            signature += [self.context is not None, self.artifacts is not None]
        fingerprint = hashlib.sha256(encode(signature).encode()).hexdigest()

        with self.checkpoint.claim(run_id):
            state = self.checkpoint.load(run_id)
            if approval is not None and (state is None or state['status'] != 'waiting_approval'):
                raise ValueError('No checkpoint is waiting for approval')
            if state is None:
                state = {'status': 'running', 'fingerprint': fingerprint, 'expires': time.time()+self.policy.wall_seconds,
                         'messages': [{'role': 'user', 'text': task}], 'steps': 0, 'model_calls': 0, 'tool_calls': 0,
                         'tokens': 0, 'action': None, 'pending': None}
                self._save(run_id, state, 'run_started')
            if state['fingerprint'] != fingerprint:
                raise ValueError('Checkpoint belongs to another task or runtime configuration')
            with self.trace.span('agentforge.run') if self.trace else nullcontext() as span:
                if span:
                    span.set_attribute('agentforge.run_id_sha256', self.trace.run(run_id))
                result = self._loop(run_id, state, approval, cancelled)
                if span:
                    span.set_attribute('agentforge.result.status', result['status'])
                    span.set_attribute('agentforge.result.model_calls', result['model_calls'])
                    span.set_attribute('agentforge.result.tool_calls', result['tool_calls'])
                return result

    def _save(self, run_id, state, event, **metadata):
        try:
            self.checkpoint.save(run_id, state, [(event, metadata), ('checkpoint_saved', {'steps': state['steps']})])
        except Exception as exc:
            raise CheckpointFailure('Could not commit runtime transition') from exc

    def _stop(self, run_id, state, status, reason):
        state.update(status=status, reason=reason)
        self._save(run_id, state, 'run_completed', status=status, reason=reason)
        return state

    def _loop(self, run_id, state, approval, cancelled):
        if state['status'] not in ('running', 'waiting_approval'):
            return state
        if state['pending']:
            if state['pending']['kind'] == 'write':
                return self._stop(run_id, state, 'interrupted', 'write_outcome_unknown')
            self._save(run_id, state, 'attempt_recovered', kind=state['pending'].get('kind'))
            state['pending'] = None
        while True:
            if cancelled():
                return self._stop(run_id, state, 'cancelled', 'cancel_requested')
            timeout = state['expires'] - time.time()
            if timeout <= 0:
                return self._stop(run_id, state, 'failed', 'deadline')
            if self.context is not None and len(state['messages']) == 1 and state['model_calls'] == 0:
                try:
                    evidence = self._payload(list(self.context(state['messages'][0]['text'], timeout=timeout)))
                except Exception as error:
                    return self._stop(run_id, state, 'failed', type(error).__name__)
                state['messages'].append({'role': 'context', 'trust': 'untrusted', 'data': evidence})
                self._save(run_id, state, 'context_prepared', items=len(evidence))
                continue
            if 'final_answer' in state:
                try:
                    accepted = self.verifier is None or self.verifier(self._payload(state['final_answer'])) is True
                    if accepted and self.artifacts is not None:
                        state['artifact'] = self.artifacts.put(encode(state['final_answer']).encode())
                except Exception as error:
                    return self._stop(run_id, state, 'failed', type(error).__name__)
                if not accepted:
                    return self._stop(run_id, state, 'failed', 'verification_failed')
                state['result'] = state['final_answer']
                return self._stop(run_id, state, 'succeeded', 'complete')
            if state['status'] == 'waiting_approval':
                if approval is None:
                    return state
                if approval[0] != state['action']['id'] or type(approval[1]) is not bool:
                    raise ValueError('Approval does not match the pending action')
                if not approval[1]:
                    return self._stop(run_id, state, 'rejected', 'approval_denied')
                state.update(status='running')
                state['action']['approved'] = True
                self._save(run_id, state, 'approval_granted', action=approval[0])
                approval = None
            reserve_model = state['action'] is None
            if state['steps'] >= self.policy.steps or (reserve_model and state['model_calls'] >= self.policy.model_calls
                    or not reserve_model and state['tool_calls'] >= self.policy.tool_calls):
                self._save(run_id, state, 'budget_exhausted', budget='steps_or_calls')
                return self._stop(run_id, state, 'failed', 'steps_or_calls')
            try:
                result = (self._model if reserve_model else self._tool)(run_id, state, timeout)
            except CheckpointFailure:
                raise
            except Exception as error:
                pending = state['pending']
                kind = pending.get('kind') if pending else None
                self._save(run_id, state, 'tool_failed' if kind in ('read', 'write') else 'decision_failed',
                           error=type(error).__name__)
                if (kind == 'read' and isinstance(error, RetryableRead)
                        and state['action']['retries'] < self.policy.read_retries):
                    state['action']['retries'] += 1
                    state['pending'] = None
                    self._save(run_id, state, 'retry_scheduled', action=state['action']['id'])
                    continue
                return self._stop(run_id, state, 'interrupted' if kind == 'write' else 'failed',
                                  'write_outcome_unknown' if kind == 'write' else type(error).__name__)
            if result is not None:
                return result

    def _model(self, run_id, state, timeout):
        messages = json.loads(encode(state['messages']))
        tools = json.loads(self.tool_specs)
        incoming = self.model.count_input(messages, tools)
        if type(incoming) is not int or incoming < 0:
            raise ValueError('Invalid input token estimate')
        output = min(self.policy.output_tokens, self.policy.total_tokens - state['tokens'] - incoming)
        if output < 1:
            self._save(run_id, state, 'budget_exhausted', budget='tokens')
            return self._stop(run_id, state, 'failed', 'token_limit')
        reserved = incoming + output
        state['steps'] += 1
        state['model_calls'] += 1
        state['tokens'] += reserved
        state['pending'] = {'kind': 'model', 'ordinal': state['model_calls']}
        self._save(run_id, state, 'budget_reserved', tokens=reserved)
        self._save(run_id, state, 'model_requested', ordinal=state['model_calls'])
        with self.trace.span('agentforge.model') if self.trace else nullcontext() as span:
            reply = self.model.respond(messages, tools, max_output_tokens=output, timeout=timeout)
            if span and type(reply.input_tokens) is int and type(reply.output_tokens) is int:
                span.set_attribute('gen_ai.usage.input_tokens', reply.input_tokens)
                span.set_attribute('gen_ai.usage.output_tokens', reply.output_tokens)
        if (type(reply.input_tokens) is not int or type(reply.output_tokens) is not int
                or not 0 <= reply.input_tokens <= incoming or not 0 <= reply.output_tokens <= output):
            raise ValueError('Model exceeded its token reservation')
        action = reply.action
        if isinstance(action, Final):
            value = self._payload(action.value)
        else:
            calls = action if isinstance(action, tuple) else (action,)
            if not 1 <= len(calls) <= min(16, self.policy.steps - state['steps'],
                                         self.policy.tool_calls - state['tool_calls']):
                raise ValueError('Tool turn exceeds remaining invocation budget')
            staged = self._calls(run_id, state, calls)
        state['tokens'] += reply.input_tokens + reply.output_tokens - reserved
        state['pending'] = None
        if isinstance(action, Final):
            state['final_answer'] = value
            self._save(run_id, state, 'model_completed', action_type='final')
            return None
        state['action'], *remaining = staged
        if staged[0].get('call_id') is not None:
            state['messages'].append({'role': 'assistant', 'calls': [
                {'id': a['call_id'], 'name': a['name'], 'arguments': a['arguments']} for a in staged]})
        if remaining:
            state['queued'] = remaining
        self._save(run_id, state, 'model_completed', action_type='tool', tool_count=len(staged))

    def _calls(self, run_id, state, calls):
        staged = []
        identifiers = {call['id'] for message in state['messages'] for call in message.get('calls', [])}
        key = f'{run_id}:{state["model_calls"]}'
        for index, call in enumerate(calls, 1):
            if not isinstance(call, ToolCall) or call.name not in self.tools or not isinstance(call.arguments, dict):
                raise ValueError('Invalid model action')
            args = self._payload(self.tools[call.name].validate(self._payload(call.arguments)))
            if not isinstance(args, dict):
                raise ValueError('Tool arguments must be an object')
            item = {'name': call.name, 'id': key if len(calls) == 1 else f'{key}:{index}',
                    'arguments': args, 'retries': 0, 'approved': False}
            if call.call_id is not None or len(calls) > 1:
                if (not isinstance(call.call_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', call.call_id)
                        or call.call_id in identifiers):
                    raise ValueError('Missing or repeated provider tool call ID')
                identifiers.add(call.call_id)
                item['call_id'] = call.call_id
            staged.append(item)
        return self._payload(staged)

    def _tool(self, run_id, state, timeout):
        action = state['action']
        tool = self.tools[action['name']]
        key = action['id']
        if tool.effect == 'write' and not action['approved']:
            state['status'] = 'waiting_approval'
            self._save(run_id, state, 'approval_required', action=key, tool=action['name'])
            return state
        state['steps'] += 1
        state['tool_calls'] += 1
        state['pending'] = {'kind': tool.effect, 'action': key}
        self._save(run_id, state, 'tool_started', action=key, tool=action['name'])
        with self.trace.span('agentforge.tool') if self.trace else nullcontext() as span:
            if span:
                span.set_attribute('gen_ai.tool.name', action['name'])
                span.set_attribute('agentforge.effect', tool.effect)
            value = self._payload(tool.invoke(self._payload(action['arguments']), Invocation(key, timeout)))
        result = {'role': 'tool', 'tool': action['name'], 'result': value}
        if 'call_id' in action:
            result['call_id'] = action['call_id']
        else:
            state['messages'].append({'role': 'assistant', 'tool': action['name'], 'arguments': action['arguments']})
        state['messages'].append(result)
        queued = state.get('queued', [])
        following = queued.pop(0) if queued else None
        if not queued:
            state.pop('queued', None)
        state.update(action=following, pending=None)
        self._save(run_id, state, 'tool_completed', action=key)
