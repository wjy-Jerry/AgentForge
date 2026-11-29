from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from app.orchestrator.state import BatchState
from app.storage.file_store import FileStore
from app.validators.artifacts import CodeValidator, TestValidator, ValidationError
from harness.acceptance import evaluate
from harness.context import search, version
from harness.contracts import Acceptance, RunRequest
from harness.planning import Plan, make_plan
from harness.tools import PatchCall, ReadCall, apply_patch, read


class GraphState(TypedDict, total=False):
    plan: dict
    completed: list[str]
    review: list[dict]
    generation_failed: bool
    acceptance: dict
    initial_failure: bool
    diagnostics: dict
    attempts: int
    signatures: list[str]
    candidate: str
    test_report: dict
    completed_task: bool


class ReviewState(TypedDict, total=False):
    query: str
    findings: list[dict]


def reviewer(root: Path):
    def collect(state: ReviewState):
        return {"findings": search(root, state["query"], limit=3)}
    graph = StateGraph(ReviewState)
    graph.add_node("collect", collect)
    graph.add_edge(START, "collect")
    graph.add_edge("collect", END)
    return graph.compile()


def adaptive_pipeline(engine, batch_id: str, workspace: Path, request: RunRequest, emit, knowledge=None, approval=None):
    original = engine.store.output_batch_dir(batch_id)
    review_graph = reviewer(original)

    def plan(_state):
        batch = engine.store.load_state(batch_id)
        spec = engine.store.resolve(batch.spec_path).read_text(encoding="utf-8")
        project_context = None
        if request.source_commit and knowledge:
            commit, count = knowledge.index(request.source_commit)
            query = " ".join(spec.splitlines()[:4])
            matches = knowledge.search(commit, query)
            project_context = {"snippets": matches, "verified": knowledge.recall(commit, request.task)}
            emit("project_context", {"commit": commit, "indexed_files": count, "citations": [
                {key: hit[key] for key in ("path", "start", "end", "digest")} for hit in matches
            ]})
        proposed = make_plan(engine.llm, spec, project_context)
        payload = proposed.model_dump()
        engine.store.write_json(workspace / "plan.json", payload)
        emit("plan_created", payload)
        return {"plan": payload, "completed": [], "attempts": 0, "signatures": []}

    def perform(state: GraphState):
        role = Plan.model_validate(state["plan"]).ready(state["completed"])
        if role is None:
            return {}
        batch = engine.store.load_state(batch_id)
        emit("node_started", {"node": role})
        update: GraphState = {"completed": [*state["completed"], role]}
        if role == "review":
            manifest = engine.store.read_json(original / "code_manifest.json")
            query = " ".join(manifest.get("business_rules", [])) or "health validation"
            findings = review_graph.invoke({"query": query})["findings"]
            update["review"] = findings
            emit("subagent_result", {"node": role, "citations": [
                {"path": row["path"], "lines": row["lines"]} for row in findings
            ]})
            status = "succeeded"
        else:
            if batch.nodes[role].status != "succeeded":
                batch = engine._execute_node_with_retries(batch, role)
            status = batch.nodes[role].status
            update["generation_failed"] = status == "failed" and role != "test"
        emit("node_finished", {"node": role, "status": status})
        return update

    def after_step(state: GraphState):
        return "verify" if state.get("generation_failed") or Plan.model_validate(state["plan"]).ready(state["completed"]) is None else "step"

    def verify(state: GraphState):
        batch = engine.store.load_state(batch_id)
        test = batch.nodes["test"].quality_check_result
        if state.get("generation_failed"):
            return {"completed_task": False}
        check = evaluate(request.task, original, engine.runner)
        report = check.model_dump()
        emit("independent_acceptance", report | {"accepted": check.accepted, "attempt": 0})
        good = check.accepted and batch.nodes["test"].status == "succeeded"
        return {
            "acceptance": report, "initial_failure": not good, "completed_task": good, "test_report": test,
            "diagnostics": {"external": report["failures"], "test_summary": str(test.get("summary", ""))[-3500:],
                            "repairable": check.exit_code == 0 and (not check.accepted
                                or test.get("test_counts", {}).get("failed", 0) > 0)},
        }

    def after_verify(state: GraphState):
        diagnostics = state.get("diagnostics", {})
        return ("repair" if diagnostics.get("repairable") and not state.get("completed_task")
                and state.get("attempts", 0) < request.repair_limit
                and getattr(engine.llm, "available", False) else "finish")

    def after_repair(state: GraphState):
        if request.require_approval and state.get("completed_task"):
            return "approve"
        return after_verify(state)

    def approve(state: GraphState):
        decision = interrupt({"candidate": state["candidate"], "attempt": state["attempts"]})
        if decision is not True:
            return {"completed_task": False}
        return {}

    def repair(state: GraphState):
        iteration = state["attempts"] + 1
        diagnostics = state["diagnostics"]
        folder = workspace / "candidates" / str(iteration)
        candidate_store = FileStore(folder)
        receipt = folder / "receipt.json"
        if receipt.is_file():
            return candidate_store.read_json(receipt)
        candidate = candidate_store.output_batch_dir(batch_id)
        source = workspace / state["candidate"] if state.get("candidate") else original
        shutil.copytree(source, candidate, dirs_exist_ok=True)
        current_version = version(candidate)
        emit("repair_started", {"attempt": iteration, "workspace_version": current_version})
        emit("plan_revised", {"revision": iteration + 1, "node": "repair", "diagnostics": diagnostics["external"]})
        update = {"attempts": iteration, "completed_task": False}
        try:
            query = json.dumps(diagnostics, ensure_ascii=False)[-3200:]
            context = search(candidate, query + " validation title", limit=3)
            read_call = engine.llm.generate_json(
                system="Choose one read-only code tool. read_file accepts a source path. search_repo accepts a query.",
                user=json.dumps({"diagnostics": diagnostics, "retrieved": context}, ensure_ascii=False),
                schema=ReadCall, metadata={"node_id": "code"},
            )
            observation = read(candidate, read_call)
            emit("tool_finished", {"tool": read_call.name, "argument": read_call.argument})
            patch = engine.llm.generate_json(
                system="Make a localized edit to fix the implementation. Tests are frozen. Return exact old and new "
                       "text for existing application code and the expected workspace_version.",
                user=f"workspace_version={current_version}\n" + json.dumps({
                    "diagnostics": diagnostics, "observation": observation, "review": state.get("review", []),
                }, ensure_ascii=False),
                schema=PatchCall, metadata={"node_id": "code"},
            )
            diff = apply_patch(candidate, patch)
            fingerprint = version(candidate)
            if fingerprint in state["signatures"]:
                raise ValueError("Candidate repeats a previously tried source version")
            update["signatures"] = [*state["signatures"], fingerprint]
            candidate_store.write_text(folder / "repair.diff", diff)
            emit("tool_finished", {"tool": "apply_patch", "attempt": iteration, "diff": diff[:9000]})
            batch = engine.store.load_state(batch_id).model_copy(deep=True)
            spec = candidate_store.copy_spec(batch_id=batch_id, source_path=engine.store.resolve(batch.spec_path))
            batch.spec_path = candidate_store.relpath(spec)
            candidate_store.save_state(batch)
            manifest = engine.store.batch_dir(batch_id) / "概要设计" / "design_manifest.json"
            candidate_store.write_text(candidate_store.batch_dir(batch_id) / "概要设计" / manifest.name,
                                       manifest.read_text(encoding="utf-8"))
            CodeValidator(candidate_store, engine.runner).validate(batch_id)
            external = evaluate(request.task, candidate, engine.runner)
            emit("independent_acceptance", external.model_dump() | {"accepted": external.accepted, "attempt": iteration})
            try:
                test_report = TestValidator(candidate_store, engine.runner).validate(batch_id)
            except ValidationError as exc:
                test_report = exc.result
            passed = external.accepted and test_report["passed"]
            update.update(
                acceptance=external.model_dump(), completed_task=passed, test_report=test_report,
                candidate=candidate.relative_to(workspace).as_posix(),
                diagnostics={"external": external.failures, "test_summary": str(test_report.get("summary", ""))[-3500:],
                             "repairable": external.exit_code == 0},
            )
        except (ValueError, SyntaxError, ValidationError) as exc:
            emit("repair_rejected", {"attempt": iteration, "reason": str(exc)[:500]})
            update["diagnostics"] = {**diagnostics, "patch_error": str(exc)[:500]}
        except Exception as exc:
            emit("repair_rejected", {"attempt": iteration, "reason": type(exc).__name__})
            update["diagnostics"] = {**diagnostics, "repairable": False}
        candidate_store.write_json(receipt, update)
        emit("repair_finished", {"attempt": iteration, "verified": update["completed_task"]})
        return update

    def finish(state: GraphState):
        batch: BatchState = engine.store.load_state(batch_id)
        batch.repair_attempts = state["attempts"]
        if state.get("completed_task") and state.get("candidate"):
            batch.nodes["test"].status = "succeeded"
            batch.nodes["test"].error_message = None
            batch.nodes["test"].quality_check_result = state["test_report"]
        failed_node = None if state.get("completed_task") else (
            next((item for item in ("design", "code", "test") if batch.nodes[item].status == "failed"), "test")
        )
        engine._finish(batch, failed_node)
        return {}

    builder = StateGraph(GraphState)
    for name, function in (("plan", plan), ("step", perform), ("verify", verify), ("repair", repair),
                           ("approve", approve), ("finish", finish)):
        builder.add_node(name, function)
    builder.add_edge(START, "plan")
    builder.add_edge("plan", "step")
    builder.add_conditional_edges("step", after_step, {"step": "step", "verify": "verify"})
    builder.add_conditional_edges("verify", after_verify, {"repair": "repair", "finish": "finish"})
    builder.add_conditional_edges("repair", after_repair, {"repair": "repair", "finish": "finish", "approve": "approve"})
    builder.add_edge("approve", "finish")
    builder.add_edge("finish", END)

    config = {"configurable": {"thread_id": batch_id}, "recursion_limit": 24}
    with SqliteSaver.from_conn_string(str(workspace / "checkpoint.sqlite")) as saver:
        graph = builder.compile(checkpointer=saver)
        previous = graph.get_state(config)
        if not previous.values:
            graph.invoke({}, config)
        elif previous.interrupts:
            if approval is not None:
                graph.invoke(Command(resume=approval), config)
        elif previous.next:
            graph.invoke(None, config)
        snapshot = graph.get_state(config)
        result = snapshot.values
        waiting = bool(snapshot.interrupts)
    output = workspace / result["candidate"] if result.get("completed_task") and result.get("candidate") else original
    acceptance = Acceptance.model_validate(result["acceptance"]) if "acceptance" in result else None
    return engine.store.load_state(batch_id), output, acceptance, result.get("initial_failure"), waiting
