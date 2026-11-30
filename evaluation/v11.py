"""Run the pinned real-model performance matrix with a single provider ledger."""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import time
from contextlib import ExitStack
from pathlib import Path

from app.config import ROOT_DIR, get_settings
from evaluation.expanded import _source_digests
from evaluation.phase6 import _git, _run_repo
from evaluation.phase6_budget import ProviderBudget
from evaluation.phase6_registry import Task, UPSTREAM_COMMIT, load_registry
from evaluation.phase6_store import ExperimentStore, _atomic
from evaluation.phase7 import SOURCE_TASKS, registry as memory_registry
from evaluation.phase8 import LIMITS, package_version
from evaluation.phase8_external import run_external
from harness.experience import ExperienceStore, MemoryDraft, MemoryRecord
from harness.experience_policy import ExperienceSession
from harness.repository_profiles import Profile, RepositoryRunRequest
from harness.repository_sandbox import RepositoryDocker

BUDGET = {"max_calls": 36, "max_tokens": 110000, "max_output_tokens": 2048}
PACKAGING_COMMIT = "d8e3b31b734926ebbcaff654279f6855a73e052f"
MEMORY_DIGEST = "08d5acf36f80a849c19e188bbfb583ffd454fa204c3942eeb58669dc70e17dd9"
DATA = Path(__file__).with_name("v11_data")
ISSUE = (
    "Cross-file public API change for the packaging library. In src/packaging/version.py, add "
    "Version.is_same_public(other: Version) -> bool. Compare PEP 440 versions ignoring the local "
    "build label, with standard version equality for equivalent release padding. Retain epoch, "
    "pre-release, post-release and dev-release semantics. In src/packaging/utils.py, add "
    "same_public_version(left: str, right: str) -> bool, parsing both strings and delegating to "
    "the Version method. Invalid input must raise packaging.version.InvalidVersion. Do not change "
    "existing equality, hashing or parsing, and keep tests untouched."
)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def packaging_task(repository: Path):
    feedback, holdout = (DATA / f"{kind}_public_versions.py" for kind in ("feedback", "holdout"))
    profile = Profile(source=repository.resolve(), commit=PACKAGING_COMMIT, issue=ISSUE, hidden=feedback,
                      write_roots=("src/packaging",), test_selector="tests/test_utils.py", allow_model=True)
    task = Task("packaging-public-versions", 2, "holdout", "repository", ("model",), "v11-packaging-v1",
                "custom issue on a pinned upstream checkout", profile=profile, feedback=feedback, holdout=holdout,
                issue=ISSUE)
    metadata = {"dataset": "agentforge-v11-v1", "task_id": task.id, "split": task.split, "version": task.version,
                "origin": task.origin, "upstream": "https://github.com/pypa/packaging", "upstream_tag": "24.2",
                "upstream_commit": PACKAGING_COMMIT, "upstream_license": "Apache-2.0 OR BSD-2-Clause",
                "issue_sha256": digest(ISSUE.encode()), "feedback_sha256": digest(feedback.read_bytes()),
                "holdout_sha256": digest(holdout.read_bytes()), "public_selector": profile.test_selector}
    return task, metadata


def schedule(seed):
    randomizer = random.Random(seed)
    cells = []
    for task, study, arms in (
        ("packaging-public-versions", "external", ("mini_legacy", "mini_compact")),
        ("packaging-public-versions", "context", ("legacy", "focused")),
        ("first-or-none", "memory", ("memory_off", "memory_on", "memory_auto")),
        ("chunked-exact", "context", ("legacy", "focused")),
    ):
        block = [{"task_id": task, "arm": arm, "mode": "model", "study": study,
                  "repeat": 1, "split": "development" if task == "chunked-exact" else "holdout"} for arm in arms]
        randomizer.shuffle(block)
        cells.extend(block)
    return cells


def followup_schedule():
    return [{"task_id": task, "arm": arm, "study": study, "mode": "model", "repeat": 2, "split": "holdout"}
            for task, arm, study in (
                ("packaging-public-versions", "mini_refit", "external"),
                ("first-or-none", "memory_auto_revised", "memory"),
                ("packaging-public-versions", "focused_repair", "repair"),
            )]


def frozen_memory(snapshot, database):
    raw = snapshot.read_bytes()
    if digest(raw) != MEMORY_DIGEST:
        raise ValueError("Expected the verified Phase 7 frozen snapshot.")
    records = [MemoryRecord.model_validate(row) for row in json.loads(raw)]
    namespaces = {record.namespace for record in records}
    if (len(namespaces) != 1 or any(record.commit != UPSTREAM_COMMIT or record.source_task not in SOURCE_TASKS
                                   or not record.active for record in records)):
        raise ValueError("Unexpected training scope in frozen memory.")
    namespace = namespaces.pop()
    reader = ExperienceStore(database)
    for record in records:
        reader.put(MemoryDraft.model_validate(record.model_dump(include=set(MemoryDraft.model_fields))))
    return reader, namespace


def run(output, more_itertools, packaging, snapshot, *, seed, limit=None, followup=None):
    output = output.resolve()
    if any(output.is_relative_to(path.resolve()) for path in (ROOT_DIR, more_itertools, packaging)):
        raise ValueError("Keep the output outside the three repositories.")
    if _git("status", "--porcelain"):
        raise ValueError("Real evaluation requires committed source.")
    settings = get_settings()
    models = (settings.design_model, settings.code_model, settings.test_model)
    if not settings.has_openai_key or not all(models) or len(set(models)) != 1:
        raise ValueError("Configure the same provider model for every role and a provider key.")
    target, metadata = packaging_task(packaging)
    tasks = {target.id: target, "chunked-exact": load_registry(more_itertools)["chunked-exact"],
             "first-or-none": memory_registry(more_itertools)["first-or-none"]}
    backend = RepositoryDocker()
    cells = followup_schedule() if followup else schedule(seed)
    manifest = {
        "schema": "agentforge-performance-v1", "commit": _git("rev-parse", "HEAD"), "source": _source_digests(),
        "schedule": cells, "seed": seed, "model": models[0], "image": backend.probe(),
        "provider_limits": BUDGET, "task_limits": LIMITS, "frozen_memory_sha256": MEMORY_DIGEST,
        "endpoint_sha256": digest((settings.openai_base_url or "").encode()),
        "mini_swe_agent": package_version("mini-swe-agent"), "comparator": "pinned upstream loop, typed tools",
        "tasks": {key: metadata if key == target.id else task.metadata() for key, task in tasks.items()},
    }
    budget_root = output
    parent_manifest = None
    if followup:
        budget_root = followup.resolve(strict=True)
        if budget_root == output or not (budget_root / "provider-budget.sqlite").is_file():
            raise ValueError("A follow-up requires the existing primary provider ledger and a separate output.")
        parent_raw = (budget_root / "manifest.json").read_bytes()
        parent_manifest = json.loads(parent_raw)
        for key in ("schema", "seed", "model", "image", "provider_limits", "task_limits", "tasks",
                    "frozen_memory_sha256", "endpoint_sha256", "mini_swe_agent"):
            if parent_manifest[key] != manifest[key]:
                raise ValueError(f"Follow-up differs from the primary study in {key}.")
        manifest["primary_manifest_sha256"] = digest(parent_raw)
    with ExitStack() as stack:
        if parent_manifest is not None:
            stack.enter_context(ExperimentStore(budget_root, parent_manifest))
        store = stack.enter_context(ExperimentStore(output, manifest))
        budget = ProviderBudget(budget_root / "provider-budget.sqlite", **BUDGET)
        budget.recover_interrupted()
        reader, namespace = frozen_memory(snapshot, output / "frozen-memory.sqlite")
        for cell in cells:
            available = budget.summary()
            if limit == 0 or available["stop_reason"] or (followup and available["remaining_calls"] < 2):
                break
            if not store.pending(cell):
                continue
            run_id = store.begin(cell)
            if limit is not None:
                limit -= 1
            task = tasks[cell["task_id"]]
            arm = cell["arm"]
            events = []

            def emit(kind, data):
                events.append({"kind": kind, "data": data})
                store.emit(run_id, kind, data)

            started = time.monotonic()
            work = output / "workspaces" / run_id
            try:
                if arm.startswith("mini_"):
                    result = run_external(task, work, emit, budget, run_id, backend, limits=LIMITS,
                                          compact_history=arm != "mini_legacy", budget_aware=arm == "mini_refit")
                else:
                    policy = {"memory_on": "on", "memory_auto": "auto", "memory_auto_revised": "auto"}.get(arm)
                    profile = Profile.model_validate(task.profile.model_dump() | LIMITS | {
                        "context_mode": "legacy" if arm == "legacy" else "focused",
                        "memory_namespace": namespace if policy else None,
                        "repair_edit_in_place": arm == "focused_repair",
                    })
                    request = RepositoryRunRequest(task=task.id, engine="adaptive", memory_policy=policy)
                    memory = ExperienceSession(reader, namespace, profile.commit, task.id, run_id,
                                               profile.memory_context_limit) if policy else None
                    result = _run_repo(task, cell, work, emit, events, budget, run_id, backend,
                                       configured=(request, profile), memory=memory)
            except Exception as error:
                emit("evaluation_exception", {"error_class": type(error).__name__})
                result = {"status": "blocked", "completed": False, "reason": type(error).__name__}
            result.setdefault("elapsed_ms", round((time.monotonic() - started) * 1000))
            result.setdefault("metrics", {}).update({
                "memory_units": sum(event["data"]["estimated_units"] for event in events
                                    if event["kind"] == "memory_injected"),
                "context_units": sum(event["data"]["estimated_tokens"] for event in events
                                     if event["kind"] == "context_packed"),
            })
            store.finish(run_id, result)
            store.export()
            _atomic(output / "provider-summary.json", json.dumps(budget.summary(), indent=2) + "\n")
            _atomic(output / "provider-requests.jsonl", "".join(json.dumps(row) + "\n" for row in budget.records()))
            print(json.dumps({"run_id": run_id, "cell": cell, "status": result["status"],
                              "reason": result.get("reason")}), flush=True)
        store.export()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("output", "more-itertools", "packaging", "snapshot"):
        parser.add_argument(f"--{argument}", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=111)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--follow-up", type=Path, help="Primary output directory with the shared provider ledger")
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")
    run(args.output, args.more_itertools, args.packaging, args.snapshot, seed=args.seed, limit=args.limit,
        followup=args.follow_up)


if __name__ == "__main__":
    main()
