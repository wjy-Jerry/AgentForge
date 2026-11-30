import pytest

from harness.workflow_backend import WorkflowLimit, run_workflow


@pytest.mark.parametrize('backend', ('native', 'langgraph'))
def test_workflow_limit_is_the_same_on_both_backends(backend):
    if backend == 'langgraph':
        pytest.importorskip('langgraph')
    invoked = []

    def again():
        invoked.append('start')
        return {'phase': 'again'}

    with pytest.raises(WorkflowLimit):
        run_workflow({'again': again}, 'again', terminal={'done'}, guard=lambda: None,
                     backend=backend, max_steps=2)
    assert invoked == ['start', 'start']
