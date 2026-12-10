"""Opt-in NativeRuntime adapter for proposing one verified, scoped repository patch."""
import hashlib
from pathlib import Path
import tempfile

from harness.artifacts import FileArtifacts
from harness.repository import Repository
from harness.repository_patch import ChangeSet, amend, git_patch
from harness.runtime_store import SQLiteCheckpointStore
from harness.sdk import ExecutionPolicy, NativeRuntime, Tool


def repository_agent(profile, model, runtime_dir: Path, runner, *, run_id: str, task: str):
    if profile.container_runtime is not None and getattr(runner, "runtime", None) != profile.container_runtime:
        raise ValueError("Repository sandbox backend does not match the configured container runtime.")
    repo = Repository(profile.source, profile.commit, file_limit=profile.source_file_limit)
    runtime_dir = runtime_dir.resolve()
    hidden = profile.hidden.resolve(strict=True)
    if (runtime_dir.is_relative_to(repo.source) or repo.source.is_relative_to(runtime_dir)
            or hidden.is_relative_to(repo.source) or hidden.is_relative_to(runtime_dir)):
        raise ValueError('Source, runtime state and private verifier must be separate')
    from harness.repository_workflow import acceptance_digest

    revision = acceptance_digest(hidden)
    identity = hashlib.sha256(f'{run_id}\0{profile.revision()}\0{revision}\0{task}'.encode()).hexdigest()
    patches = FileArtifacts(runtime_dir / 'verified-patches' / identity)
    store = SQLiteCheckpointStore(runtime_dir / 'checkpoints')
    patch_schema = ChangeSet.model_json_schema()

    def read_validate(args):
        if set(args) != {'path'} or not isinstance(args['path'], str) or args['path'] not in repo.files:
            raise ValueError('Read requires an existing pinned repository path')
        return args

    def propose_validate(args):
        return ChangeSet.model_validate(args).model_dump(mode='json')

    def verify_and_stage(args, invocation):
        import time

        deadline = time.monotonic() + invocation.timeout
        with tempfile.TemporaryDirectory(prefix='af-sdk-repair-', dir=runtime_dir) as temporary:
            work = Path(temporary)
            base = repo.snapshot(work / 'base')
            changes = amend(base, repo.commit, {}, ChangeSet.model_validate(args), profile)
            patch = git_patch(base, changes).encode()
            if not patch or len(patch) > 128_000:
                raise ValueError('Verified patch exceeds bounds')
            candidate = repo.snapshot(work / 'candidate')
            for name, content in changes.items():
                path = candidate / name
                if content is None:
                    path.unlink()
                else:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(content.encode())

            def check(path, independent):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError('Repository verification deadline exhausted')
                return runner.test(path, selector=None if independent else profile.test_selector,
                                   hidden=hidden if independent else None, timeout=min(profile.test_timeout, remaining))

            before, after = check(base, False), check(candidate, False)
            original, accepted = check(base, True), check(candidate, True)
            reports = (before, after, original, accepted)
            if (any(result.exit_code not in (0, 1) or result.counts.get('errors') or not result.counts.get('tests')
                    for result in reports) or not accepted.passed
                    or (profile.require_baseline_rejection and original.exit_code != 1)
                    or set(after.failures) - set(before.failures)
                    or after.counts['tests'] - after.counts.get('skipped', 0)
                    < before.counts['tests'] - before.counts.get('skipped', 0)):
                return {'accepted': False}
            return {'accepted': True, 'patch': patches.put(patch)}

    def verify(result):
        if not isinstance(result, str):
            return False
        try:
            return patches.read(result).startswith(b'diff --git ')
        except (OSError, ValueError):
            return False

    tools = {
        'read_source': Tool(read_validate, lambda args, _: repo.read(args['path'], limit=80),
                            description='Read a bounded excerpt from the pinned Python repository',
                            input_schema={'type': 'object', 'properties': {'path': {'type': 'string'}},
                                          'required': ['path'], 'additionalProperties': False}),
        'verify_patch': Tool(propose_validate, verify_and_stage, effect='write',
                             description='Verify a scoped patch in isolation and stage a digest-addressed artifact',
                             input_schema=patch_schema),
    }
    from harness.repository_patch import workspace_version

    def context(task, *, timeout):
        return [{'repository_commit': repo.commit, 'workspace_version': workspace_version(repo.commit, {}),
                 'write_roots': profile.write_roots, 'matches': repo.search(task, limit=3),
                 'completion': 'Return the exact patch digest from verify_patch if acceptance succeeds.'}]

    runtime = NativeRuntime(model, tools, store, version=f'repository-sdk/1:{identity}',
                            policy=ExecutionPolicy(model_calls=profile.model_call_limit, tool_calls=profile.tool_call_limit,
                                                   total_tokens=profile.model_token_limit, wall_seconds=profile.wall_time_seconds),
                            context=context, verifier=verify)

    def run(*, approval=None, cancelled=lambda: False):
        return runtime.run(run_id, task, approval=approval, cancelled=cancelled)

    return run
