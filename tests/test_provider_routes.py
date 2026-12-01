import pytest

from harness.function_model import Capabilities, FunctionModel
from harness.provider_routes import ProviderRoutes, Route


def test_capabilities_rate_circuit_and_no_after_send_fallback():
    called = []
    clock = [0.]
    caps = Capabilities(True, True, True)

    def busy(*_):
        called.append('first')
        raise ConnectionError('fixture')

    def second(*_):
        called.append('second')
        return {'safe': True}

    routes = ProviderRoutes([Route('first', caps, busy, 3), Route('second', caps, second, 1)],
                            failures=1, cooldown=2, clock=lambda: clock[0])
    with pytest.raises(ConnectionError):
        routes.send({}, 2)
    assert called == ['first']
    assert routes.send({}, 2) == {'safe': True}
    with pytest.raises(TimeoutError):
        routes.send({}, 2)
    clock[0] = 3.
    with pytest.raises(ConnectionError):
        routes.send({}, 2)
    assert called == ['first', 'second', 'first']


def test_stream_cancellation_closes_the_transport():
    closed = []
    cancellation = [False]

    def send(*_):
        try:
            yield {'choices': [], 'usage': {'prompt_tokens': 1, 'completion_tokens': 0}}
            cancellation[0] = True
            yield {'choices': []}
        finally:
            closed.append(True)

    model = FunctionModel('fixture', send, stream=True, cancelled=lambda: cancellation[0])
    with pytest.raises(InterruptedError):
        model.respond([{'role': 'user', 'text': 'fixture'}], [], max_output_tokens=5, timeout=1)
    assert closed == [True]
