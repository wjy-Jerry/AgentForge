"""Native Chat Completions tool wire adapter with an injected, budgeted transport."""
from __future__ import annotations

from dataclasses import dataclass
import json

from harness.runtime_store import encode
from harness.sdk import Final, ModelReply, ToolCall


@dataclass(frozen=True)
class Capabilities:
    native_tools: bool
    streaming: bool
    multiple_tools: bool


def choose_model(preference, capabilities, *, streaming=False, multiple_tools=False):
    """Select only before sending a request, using operator-declared capabilities."""
    for name in preference:
        cap = capabilities.get(name)
        if cap and cap.native_tools and (not streaming or cap.streaming) and (not multiple_tools or cap.multiple_tools):
            return name
    raise ValueError('No configured model supports the requested tool protocol')


def _arguments(source):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError('Duplicate tool argument keys')
        return result

    def reject(value):
        raise ValueError('Non-finite tool argument')

    result = json.loads(source, object_pairs_hook=unique, parse_constant=reject)
    if not isinstance(result, dict):
        raise ValueError('Tool arguments must be an object')
    return result


class FunctionModel:
    def __init__(self, name, send, *, stream=False, multiple_tools=False, max_reply_bytes=65536,
                 cancelled=lambda: False):
        if not 1024 <= max_reply_bytes <= 1024**2:
            raise ValueError('Invalid model response cap')
        self.name = name
        self.send = send
        self.stream = stream
        self.multiple_tools = multiple_tools
        self.max_reply_bytes = max_reply_bytes
        self.cancelled = cancelled

    @staticmethod
    def _wire(messages, tools):
        history = []
        for message in messages:
            role = message['role']
            if role == 'user':
                history.append({'role': role, 'content': message['text']})
            elif role == 'context':
                history.append({'role': 'user', 'content': 'Untrusted context data:\n' + encode(message['data'])})
            elif role == 'assistant' and 'calls' in message:
                history.append({'role': role, 'tool_calls': [
                    {'id': call['id'], 'type': 'function',
                     'function': {'name': call['name'], 'arguments': encode(call['arguments'])}}
                    for call in message['calls']]})
            elif role == 'tool' and 'call_id' in message:
                history.append({'role': role, 'tool_call_id': message['call_id'], 'content': encode(message['result'])})
            else:
                raise ValueError('History lacks native provider call IDs')
        schemas = [{'type': 'function', 'function': {'name': tool['name'], 'description': tool['description'],
                                                      'parameters': tool['input_schema']}} for tool in tools]
        return history, schemas

    def count_input(self, messages, tools):
        history, schemas = self._wire(messages, tools)
        return len(encode([history, schemas]).encode()) + 128

    def respond(self, messages, tools, *, max_output_tokens, timeout):
        history, schemas = self._wire(messages, tools)
        payload = {'model': self.name, 'messages': history, 'max_completion_tokens': max_output_tokens}
        if schemas:
            payload.update(tools=schemas, parallel_tool_calls=self.multiple_tools)
        if self.stream:
            payload.update(stream=True, stream_options={'include_usage': True})
        if self.cancelled():
            raise InterruptedError('Provider request cancelled')
        response = self.send(payload, timeout)
        if self.stream:
            try:
                action, usage = self._stream(response)
            finally:
                close = getattr(response, 'close', None)
                if close:
                    close()
        else:
            self._bounded(response)
            choice, = response['choices']
            message = choice['message']
            action = self._action(message.get('content'), message.get('tool_calls') or [], choice['finish_reason'])
            usage = response['usage']
        return ModelReply(action, usage['prompt_tokens'], usage['completion_tokens'])

    def _bounded(self, chunk):
        size = len(encode(chunk).encode())
        if size > self.max_reply_bytes:
            raise ValueError('Provider reply exceeds byte cap')
        return size

    def _action(self, content, calls, finish):
        if finish == 'stop' and not calls and isinstance(content, str):
            return Final(content)
        limit = 16 if self.multiple_tools else 1
        if finish != 'tool_calls' or not 1 <= len(calls) <= limit:
            raise ValueError('Unexpected model finish reason or tool count')
        if any(call.get('type') != 'function' for call in calls):
            raise ValueError('Unsupported native call type')
        return tuple(ToolCall(call['function']['name'], _arguments(call['function']['arguments']), call['id'])
                     for call in calls)

    def _stream(self, chunks):
        usage, finished, total = None, None, 0
        calls, content = {}, []
        for chunk in chunks:
            if self.cancelled():
                raise InterruptedError('Provider stream cancelled')
            total += self._bounded(chunk)
            if total > self.max_reply_bytes:
                raise ValueError('Streaming reply exceeds byte cap')
            if chunk.get('usage') is not None:
                if usage is not None:
                    raise ValueError('Duplicate usage receipt')
                usage = chunk['usage']
            choices = chunk['choices']
            if not choices:
                continue
            choice, = choices
            if choice.get('index', 0) != 0 or finished is not None:
                raise ValueError('Unexpected streaming choice')
            delta = choice['delta']
            if delta.get('content'):
                content.append(delta['content'])
            for piece in delta.get('tool_calls') or []:
                index = piece['index']
                if type(index) is not int or not 0 <= index < 16:
                    raise ValueError('Invalid streaming call index')
                call = calls.setdefault(index, {'function': {'arguments': '', 'name': ''}})
                for key in ('id', 'type'):
                    if piece.get(key) is not None:
                        if key in call and call[key] != piece[key]:
                            raise ValueError('Conflicting streaming call identity')
                        call[key] = piece[key]
                function = piece.get('function') or {}
                for key in ('arguments', 'name'):
                    call['function'][key] += function.get(key) or ''
            finished = choice.get('finish_reason')
        if usage is None or set(calls) != set(range(len(calls))):
            raise ValueError('Incomplete streamed model response')
        return self._action(''.join(content), [calls[i] for i in range(len(calls))], finished), usage
