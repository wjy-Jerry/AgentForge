import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

from harness import persistence
from harness.contracts import RunRequest


def test_worker_restart_preserves_active_budget_across_approval_pause(tmp_path, monkeypatch):
    clock = SimpleNamespace(now=100)
    monkeypatch.setattr(persistence, 'time', SimpleNamespace(time=lambda: clock.now))
    store = persistence.RunStore(tmp_path / 'runs')
    run = store.create(RunRequest(task='records', engine='adaptive', require_approval=True))
    with store.workspace_claim(run) as claim:
        assert claim[1:] == (0, None)
        clock.now = 110
        store.finish(run, {'waiting_approval': True})
    clock.now = 150
    assert store.resume(run, approved=True)
    clock.now = 200
    with store.workspace_claim(run) as claim:
        assert claim[1:] == (10, True)
    clock.now = 205
    recovered = persistence.RunStore(store.root)
    with recovered.workspace_claim(run) as claim:
        assert claim[1:] == (15, True)
        clock.now = 208
        recovered.finish(run, {'completed': True})
    assert recovered.get(run)['status'] == 'succeeded'
    with persistence.RunStore(store.root).connect() as db:
        assert db.execute('SELECT active_seconds FROM runs WHERE id=?', (run,)).fetchone()[0] == 18


def test_worker_process_exit_releases_claim_and_preserves_run(tmp_path):
    store = persistence.RunStore(tmp_path / 'runs')
    run = store.create(RunRequest(task='records'), key='process-exit')
    code = '''
import os, sys
from pathlib import Path
from harness.persistence import RunStore
store = RunStore(Path(sys.argv[1]))
with store.workspace_claim(sys.argv[2]) as claim:
    assert claim is not None
    store.emit(sys.argv[2], 'before_exit', {})
    os._exit(23)
'''
    env = os.environ | {'PYTHONPATH': str(Path(__file__).resolve().parents[1])}
    ended = subprocess.run([sys.executable, '-c', code, str(store.root), run], env=env, timeout=20)
    assert ended.returncode == 23
    reopened = persistence.RunStore(store.root)
    assert reopened.create(RunRequest(task='records'), key='process-exit') == run
    with reopened.workspace_claim(run) as claim:
        assert claim is not None
        with persistence.RunStore(store.root).workspace_claim(run) as duplicate:
            assert duplicate is None
        reopened.finish(run, {'completed': True})
    assert reopened.get(run)['status'] == 'succeeded'
    assert [entry['kind'] for entry in reopened.events(run, 0)] == [
        'queued', 'running', 'before_exit', 'recovered', 'succeeded']
