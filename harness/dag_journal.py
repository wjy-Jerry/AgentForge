"""SQLite-backed task checkpoints and conservative intent recovery."""
from dataclasses import asdict

from harness.dag import TaskResult, run_dag


def run_checkpointed(tasks, *, store, run_id, **options):
    with store.claim(run_id):
        checkpoint = store.load(run_id) or {'results': {}}
        results = checkpoint['results']
        previous = {name: TaskResult(**value) for name, value in results.items()}
        unknown = {name for name, value in previous.items() if value.failure in
                   {'write_outcome_unknown', 'write_reconciliation_required'}}
        if unknown - {task.id for task in tasks if task.writes}:
            raise ValueError('Previous write intent requires reconciliation before removing or replacing its task')

        def persist(name, result, event):
            results[name] = asdict(result)
            store.save(run_id, checkpoint, [(event, {'task': name, 'status': result.status})])

        def write_started(name, lineage):
            persist(name, TaskResult(lineage, 'failed', attempts=1, failure='write_outcome_unknown'), 'dag_write_intent')

        return run_dag(tasks, previous=previous, on_write_started=write_started,
                       on_result=lambda name, result: persist(name, result, 'dag_outcome'), **options)
