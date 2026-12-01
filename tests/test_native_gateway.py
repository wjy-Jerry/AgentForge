from types import SimpleNamespace

import pytest

from harness.model_gateway import MeteredAdapter


def test_native_gateway_reuses_ledger_without_hidden_retries():
    calls = []

    def create(**request):
        calls.append(request)
        return SimpleNamespace(model_dump=lambda: {'choices': [{'finish_reason': 'stop',
                 'message': {'content': 'fixture'}}], 'usage': {'prompt_tokens': 1, 'completion_tokens': 1}})

    adapter = MeteredAdapter.__new__(MeteredAdapter)
    adapter.settings = SimpleNamespace(design_model=None, code_model='fixture', test_model=None)
    adapter._client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    adapter.ledger = SimpleNamespace(retries=0, invoke=lambda method, **kwargs: method(**(kwargs | {'timeout': 60})))
    provider = adapter.native_function_model('fixture')
    assert provider.respond([{'role': 'user', 'text': 'fixture'}], [], max_output_tokens=2,
                            timeout=1).action.value == 'fixture'
    assert calls[0]['timeout'] == 1 and len(calls) == 1
    adapter.ledger.retries = 1
    with pytest.raises(ValueError):
        adapter.native_function_model('fixture')
