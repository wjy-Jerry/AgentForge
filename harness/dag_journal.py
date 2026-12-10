"""SQLite-backed task checkpoints and conservative intent recovery."""
from dataclasses import asdict, replace

from harness.dag import TaskResult, run_dag


def run_checkpointed(tasks, *, store, run_id, **options):
    writers = {task.id for task in tasks if task.writes}
    with store.claim(run_id):
        checkpoint = store.load(run_id) or {'results': {}}
        results = checkpoint['results']
        previous = {name: TaskResult(**value) for name, value in results.items()}
        unknown = {name for name, value in previous.items() if value.failure in
                   {'write_outcome_unknown', 'write_reconciliation_required'}}
        # Older checkpoints stored the exception type after recording a write intent.
        # Pair the latest result with its preceding intent to preserve that evidence.
        legacy = {name for name, result in previous.items()
                  if result.status == 'failed' and result.attempts} - writers - unknown
        if legacy:
            intents = set()
            last_write_outcome = set()
            for _, event, data in store.events(run_id):
                if event in {'dag_write_intent', 'dag_outcome'} and (name := data['task']) in legacy:
                    if event == 'dag_write_intent':
                        intents.add(name)
                    elif name in intents:
                        last_write_outcome.add(name)
                        intents.remove(name)
                    else:
                        last_write_outcome.discard(name)
            unknown.update(last_write_outcome)
        if unknown - writers:
            raise ValueError('Previous write intent requires reconciliation before removing or replacing its task')

        def persist(name, result, event):
            results[name] = asdict(result)
            store.save(run_id, checkpoint, [(event, {'task': name, 'status': result.status})])

        def write_started(name, lineage):
            persist(name, TaskResult(lineage, 'failed', attempts=1, failure='write_outcome_unknown'), 'dag_write_intent')

        def finished(name, result):
            if (name in writers and result.status == 'failed' and result.attempts
                    and result.failure != 'write_reconciliation_required'):
                result = replace(result, failure='write_outcome_unknown')
            persist(name, result, 'dag_outcome')

        return run_dag(tasks, previous=previous, on_write_started=write_started,
                       on_result=finished, **options)
