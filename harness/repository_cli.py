"""Submit and execute a profiled repository task using the durable worker."""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from harness.repository_profiles import RepositoryRunRequest, RepositoryRunStore, load_profiles
from harness.repository_workflow import run_repository


def work_repository_once(store: RepositoryRunStore, profiles):
    for run_id in store.pending():
        with store.workspace_claim(run_id) as claim:
            if claim is None:
                continue
            request, active, approval = claim
            start = time.perf_counter()
            memory = None
            try:
                profile = profiles[request.task]
                if request.uses_memory:
                    from harness.experience import ExperienceStore
                    from harness.experience_policy import ExperienceSession

                    if not profile.memory_namespace:
                        raise ValueError("Memory is not configured for this repository profile.")
                    memory = ExperienceSession(ExperienceStore(store.root.parent / "experience.sqlite3"),
                                               profile.memory_namespace, profile.commit, request.task,
                                               run_id, profile.memory_context_limit)
                history = store.model_calls(run_id)
                result = run_repository(
                    request, profile, store.root / run_id, lambda kind, event: store.emit(run_id, kind, event),
                    remaining_seconds=profile.wall_time_seconds - active - (time.perf_counter() - start),
                    cancelled=lambda: store.cancel_requested(run_id), approval=approval, model_history=history,
                    memory=memory,
                )
            except Exception as error:
                store.emit(run_id, "repository_task_error", {"error_class": type(error).__name__})
                result = {"completed": False, "reason": type(error).__name__}
            store.finish(run_id, result)
            if memory and store.get(run_id)["status"] in {"succeeded", "failed"}:
                from harness.experience_policy import consolidate

                try:
                    records = consolidate(memory.store, memory.namespace, memory.commit, request.task,
                                          run_id, result, store.events(run_id, 0))
                    store.emit(run_id, "memory_consolidated", {"records": [record.id for record in records],
                                                              "model_calls": 0})
                except (ValueError, OSError, RuntimeError) as exc:
                    store.emit(run_id, "memory_consolidation_error", {"error_class": type(exc).__name__})
            return True
    return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profiles", type=Path, required=True)
    parser.add_argument("--root", type=Path, required=True)
    sub = parser.add_subparsers(dest="action", required=True)
    start = sub.add_parser("run")
    start.add_argument("profile")
    start.add_argument("--engine", choices=("auto", "hardening", "fixed", "adaptive", "parallel"), default="auto")
    start.add_argument("--routing-policy", choices=("rules", "assisted"), default="rules")
    memory = start.add_mutually_exclusive_group()
    memory.add_argument("--memory", action="store_true")
    memory.add_argument("--memory-policy", choices=("on", "auto"))
    resume = sub.add_parser("approve")
    resume.add_argument("run_id")
    resume.add_argument("--reject", action="store_true")
    show = sub.add_parser("report")
    show.add_argument("run_id")
    args = parser.parse_args()
    profiles = load_profiles(args.profiles)
    store = RepositoryRunStore(args.root)
    if args.action == "run":
        profile = profiles.get(args.profile)
        if profile is None:
            parser.error("Unknown repository profile.")
        run_id = store.create(RepositoryRunRequest(task=args.profile, engine=args.engine,
                                                    routing_policy=args.routing_policy,
                                                    require_approval=profile.require_approval,
                                                    memory_enabled=args.memory,
                                                    memory_policy=args.memory_policy,
                                                    profile_revision=profile.revision()))
    else:
        run_id = args.run_id
        if store.get(run_id) is None:
            parser.error("Unknown repository run.")
        if args.action == "approve" and not store.resume(run_id, not args.reject):
            parser.error("Repository run is not awaiting approval.")
    if args.action != "report":
        print(json.dumps({"id": run_id}), flush=True)
        while store.get(run_id)["status"] in {"queued", "running"} and work_repository_once(store, profiles):
            pass
    result = store.get(run_id)
    print(json.dumps({"id": run_id, "status": result["status"], "result": result["result"],
                      "events": store.events(run_id, 0)}, ensure_ascii=False, indent=2))
    if result["status"] not in {"succeeded", "paused"}:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
