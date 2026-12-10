"""Frozen repository tasks and a zero-model Docker baseline preflight."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from evaluation.phase6_registry import Task, UPSTREAM, UPSTREAM_COMMIT
from evaluation.v11 import PACKAGING_COMMIT
from harness.repository import Repository
from harness.repository_profiles import Profile
from harness.repository_sandbox import RepositoryDocker

DATA = Path(__file__).with_name("advanced_data")
DATASET = "agentforge-advanced-repair-holdout-v1"
_UPSTREAM = {
    "packaging-name-newline": ("https://github.com/pypa/packaging", "24.2", PACKAGING_COMMIT,
                               "Apache-2.0 OR BSD-2-Clause"),
    "itertools-run-starts": (UPSTREAM, "v10.8.0", UPSTREAM_COMMIT, "MIT"),
}
_ISSUES = {
    "packaging-name-newline": (
        "In src/packaging/utils.py, canonicalize_name with validate=True currently accepts some malformed "
        "distribution names followed by a trailing newline, and is_normalized_name can treat newline-terminated "
        "values as normalized. Validate the complete value in both functions. Keep the existing accepted spelling, "
        "validation exception type, and canonicalization behavior when validate=False. Change library code only."
    ),
    "itertools-run-starts": (
        "Add run_starts(iterable, *, key=None) in more_itertools/more.py and explicitly re-export the same API "
        "from more_itertools/__init__.py without changing the more module's __all__. Lazily yield each "
        "(zero_based_index, original_item) where a new adjacent run starts. Consecutive items belong to the same "
        "run when equal, or when their keys are equal if key is supplied. Apply key exactly once per consumed item. "
        "Support keys and values that are not hashable, single-pass inputs, empty inputs, and infinite streams. "
        "Yield a run's first item as soon as it is read without advancing past it. Change library code only."
    ),
}


def advanced_tasks(more_itertools: Path, packaging: Path) -> dict[str, Task]:
    metadata = {
        "packaging-name-newline": (packaging, ("src/packaging",), "tests/test_utils.py", 1, True),
        "itertools-run-starts": (more_itertools, ("more_itertools",), "tests/test_more.py", 2, False),
    }
    tasks = {}
    for task_id, (repository, roots, selector, level, reproduction) in metadata.items():
        issue = _ISSUES[task_id]
        stem = task_id.replace("-", "_")
        feedback, holdout = (DATA / f"{kind}_{stem}.py" for kind in ("feedback", "holdout"))
        profile = Profile(source=repository.resolve(), commit=_UPSTREAM[task_id][2], issue=issue, hidden=feedback,
                          write_roots=roots, test_selector=selector, allow_model=True, require_approval=True,
                          require_baseline_rejection=True, reproduce_bug=reproduction)
        tasks[task_id] = Task(task_id, level, "holdout", "repository", ("model",), DATASET,
                              "custom issue on a pinned upstream checkout", profile=profile,
                              holdout=holdout, feedback=feedback, issue=issue)
    return tasks


def advanced_task_metadata(task: Task) -> dict:
    upstream, tag, commit, license_name = _UPSTREAM[task.id]
    if task.profile.commit != commit:
        raise ValueError("The task checkout does not match its frozen upstream commit")
    row = {
        "dataset": DATASET, "task_id": task.id, "version": task.version, "split": task.split,
        "kind": task.kind, "level": task.level, "modes": list(task.modes), "origin": task.origin,
        "upstream": upstream, "upstream_tag": tag, "upstream_commit": commit, "upstream_license": license_name,
        "issue": task.issue, "issue_sha256": hashlib.sha256(task.issue.encode()).hexdigest(),
        "feedback_sha256": hashlib.sha256(task.feedback.read_bytes()).hexdigest(),
        "holdout_sha256": hashlib.sha256(task.holdout.read_bytes()).hexdigest(),
        "public_selector": task.profile.test_selector, "write_roots": list(task.profile.write_roots),
        "reproduction_applicable": task.profile.reproduce_bug,
    }
    row["task_sha256"] = hashlib.sha256(json.dumps(row, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return row


def preflight(tasks, backend, workspace):
    report = {"schema": "advanced-holdout-baselines-v1", "mode": "offline_docker_preflight",
              "docker_image": backend.probe(), "model_requests": 0, "tasks": []}
    for task in tasks.values():
        profile = task.profile
        with TemporaryDirectory(dir=workspace) as folder:
            snapshot = Repository(profile.source, profile.commit,
                                  file_limit=profile.source_file_limit).snapshot(Path(folder) / "baseline")
            public = backend.test(snapshot, selector=profile.test_selector, timeout=45)
            feedback = backend.test(snapshot, hidden=task.feedback, timeout=45)
            holdout = backend.test(snapshot, hidden=task.holdout, timeout=45)

        def genuine_failure(result):
            return (result.exit_code == 1 and result.counts.get("failures", 0) > 0
                    and result.counts.get("errors") == 0)

        report["tasks"].append({
            "task": advanced_task_metadata(task),
            "baseline": {"public": public.to_dict(include_output=False),
                         "feedback": feedback.to_dict(include_output=False),
                         "holdout": holdout.to_dict(include_output=False)},
            "preflight_passed": public.passed and genuine_failure(feedback) and genuine_failure(holdout),
        })
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("more-itertools", "packaging", "workspace", "output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args()
    tasks = advanced_tasks(args.more_itertools, args.packaging)
    if any(path.resolve().is_relative_to(task.profile.source)
           for task in tasks.values() for path in (args.workspace, args.output)):
        parser.error("Keep snapshots and evidence outside the upstream checkouts")
    report = preflight(tasks, RepositoryDocker(), args.workspace)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for row in report["tasks"]:
        print(row["task"]["task_id"], row["preflight_passed"],
              {name: result["exit_code"] for name, result in row["baseline"].items()})
    if not all(row["preflight_passed"] for row in report["tasks"]):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
