from pathlib import Path
import subprocess
import sys
from threading import Event
import unittest

from harness.dag import Task, run_dag
from harness.dag_journal import run_checkpointed
from harness.runtime_store import SQLiteCheckpointStore


class ReadyDAGTests(unittest.TestCase):
    def test_chain_can_progress_while_unrelated_root_is_running(self):
        child_finished = Event()
        tasks = [Task('slow', '1', lambda _: child_finished.wait(2)),
                 Task('fast', '1', lambda _: 1),
                 Task('child', '1', lambda _: child_finished.set(), after=('fast',))]
        output = run_dag(tasks, workers=2, strategy='ready')
        assert output['slow'].value is True
        assert list(output) == ['fast', 'slow', 'child']

    def test_unknown_write_survives_process_exit_and_cancelled_resume(self, tmp_path=None):
        import tempfile

        with tempfile.TemporaryDirectory() as work:
            child = """
import os, sys
from pathlib import Path
from harness.dag import Task
from harness.dag_journal import run_checkpointed
from harness.runtime_store import SQLiteCheckpointStore
def effect(_):
    Path(sys.argv[1], 'effect').write_text('one')
    os._exit(19)
run_checkpointed([Task('w','1',effect,writes=('effect',))], store=SQLiteCheckpointStore(Path(sys.argv[1])), run_id='hard', strategy='ready')
"""
            process = subprocess.run([sys.executable, '-S', '-c', child, work],
                                     cwd=Path(__file__).resolve().parents[1], timeout=20)
            assert process.returncode == 19
            assert (Path(work) / 'effect').read_text() == 'one'
            store = SQLiteCheckpointStore(Path(work))
            cancellation = Event()
            cancellation.set()
            tasks = [Task('w', '2', lambda _: self.fail('write replayed'), writes=('effect',))]
            failed = run_checkpointed(tasks, store=store, run_id='hard', strategy='ready', cancellation=cancellation)
            assert failed['w'].failure == 'write_reconciliation_required'
            cancellation.clear()
            failed = run_checkpointed(tasks, store=store, run_id='hard', strategy='ready', cancellation=cancellation)
            assert failed['w'].failure == 'write_reconciliation_required'
