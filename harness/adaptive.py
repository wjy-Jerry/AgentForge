from __future__ import annotations

import ast
import json
import operator
import shutil
import sqlite3
from pathlib import Path
from time import perf_counter
from typing import Annotated, TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, Send, interrupt

from app.orchestrator.state import BatchState
from app.storage.file_store import FileStore
from app.validators.artifacts import CodeValidator, TestValidator, ValidationError
from harness.acceptance import evaluate
from harness.context import search, source_files, version
from harness.contracts import Acceptance, RunRequest
from harness.planning import REVIEW_ROLES, Plan, Role, make_plan
from harness.tools import PatchCall, ReadCall, apply_patch, read


class ReviewResult(TypedDict):
    findings: list[dict]
    unresolved_routes: list[str]
    duration_ms: int
    error_type: str | None


class ReviewJob(TypedDict):
    role: Role
    query: str
    routes: list[tuple[str, str]]


class GraphState(TypedDict, total=False):
    plan: dict
    completed: list[str]
    review: list[dict]
    review_wave: list[Role]
    review_version: str
    review_query: str
    review_routes: list[tuple[str, str]]
    review_results: Annotated[dict[str, ReviewResult], operator.or_]
    generation_failed: bool
    acceptance: dict
    initial_acceptance: dict
    initial_failure: bool
    diagnostics: dict
    attempts: int
    tool_attempts: int
    signatures: list[str]
    candidate: str
    test_report: dict
    completed_task: bool


def contract_evidence(root: Path, routes: list[tuple[str, str]]) -> tuple[list[dict], list[str]]:
    """Locate static route declarations without importing generated application code."""
    expected = {(method, path) for method, path in routes}
    matches = {}
    for path in source_files(root):
        if path.suffix != ".py":
            continue
        source = path.read_text(encoding="utf-8")
        lines = source.splitlines()
        for node in ast.walk(ast.parse(source, filename=path.name)):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for decorator in node.decorator_list:
                if not isinstance(decorator, ast.Call) or not isinstance(decorator.func, ast.Attribute):
                    continue
                argument = decorator.args[0] if decorator.args else next(
                    (keyword.value for keyword in decorator.keywords if keyword.arg == "path"), None
                )
                if not isinstance(argument, ast.Constant) or not isinstance(argument.value, str):
                    continue
                route = (decorator.func.attr.upper(), argument.value)
                if route in expected and route not in matches:
                    start = decorator.lineno
                    end = min(node.end_lineno or node.lineno, start + 11)
                    matches[route] = {
                        "path": path.relative_to(root).as_posix(), "lines": f"{start}-{end}",
                        "text": "\n".join(lines[start - 1:end])[:1000],
                    }
    citations = [matches[(method, path)] for method, path in routes if (method, path) in matches][:4]
    return citations, [f"{method} {path}" for method, path in routes if (method, path) not in matches]


def collect_review(root: Path, job: ReviewJob) -> tuple[list[dict], list[str]]:
    if job["role"] == "contract_review":
        return contract_evidence(root, job["routes"])
    return search(root, job["query"], limit=3), []


class ToolDenied(ValueError):
    """A model-selected operation could not enter the execution boundary."""


class RepairToolGate:
    def __init__(self, store: FileStore, prior: int, request: RunRequest, emit):
        self.store = store
        self.path = store.root_dir / "tool-journal.json"
        self.entries = store.read_json(self.path) if self.path.is_file() else []
        self.prior = prior
        self.allowed = request.allowed_tools
        self.limit = request.tool_call_limit
        self.emit = emit

    @property
    def attempts(self) -> int:
        return self.prior + len(self.entries)

    def authorize(self, tool: str, slot: str) -> int:
        previous = next((entry for entry in self.entries if entry["slot"] == slot), None)
        if previous:
            # A crash can happen between dispatch and checkpoint. The original workspace remains publishable.
            self.emit("tool_denied", {"tool": tool, "tool_call": previous["tool_call"], "reason": "already_reserved"})
            raise ToolDenied("An in-flight tool reservation cannot be replayed implicitly")
        reason = "budget_exhausted" if self.attempts >= self.limit else ("permission_denied" if tool not in self.allowed else None)
        operation = {"tool": tool, "slot": slot, "tool_call": self.attempts + 1, "reason": reason}
        self.entries.append(operation)
        self.store.write_json(self.path, self.entries)
        if reason:
            self.emit("tool_denied", operation)
            raise ToolDenied(reason)
        self.emit("tool_started", operation)
        return operation["tool_call"]

    def execute(self, tool, slot, function, *arguments):
        call = self.authorize(tool, slot)
        started = perf_counter()
        try:
            result = function(*arguments)
        except Exception as exc:
            self.emit("tool_failed", {"tool": tool, "tool_call": call,
                                      "duration_ms": round((perf_counter() - started) * 1000),
                                      "error_type": type(exc).__name__})
            raise
        return result, {"tool": tool, "tool_call": call, "duration_ms": round((perf_counter() - started) * 1000)}


def adaptive_pipeline(engine, batch_id: str, workspace: Path, request: RunRequest, emit, knowledge=None, approval=None):
    original = engine.store.output_batch_dir(batch_id)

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
        if request.mode == "model":
            from harness.mcp_tools import get_project_context

            notes = get_project_context(emit=emit, deadline=getattr(getattr(engine.llm, "ledger", None), "deadline", None))
            if notes:
                project_context = {**(project_context or {}), "external_project_notes": notes}
        proposed = make_plan(engine.llm, spec, project_context, parallel_reviews=request.parallel_reviews)
        payload = proposed.model_dump()
        engine.store.write_json(workspace / "plan.json", payload)
        emit("plan_created", payload)
        return {"plan": payload, "completed": [], "attempts": 0, "tool_attempts": 0, "signatures": []}

    def perform(state: GraphState):
        ready = Plan.model_validate(state["plan"]).ready(state["completed"])
        if not ready:
            return {}
        reviews = [role for role in ready if role in REVIEW_ROLES]
        if reviews:
            manifest = engine.store.read_json(original / "code_manifest.json")
            source_version = version(original)
            routes = [(route["method"].upper(), route["path"]) for route in manifest["api_routes"][:40]]
            emit("subagent_wave_started", {"nodes": reviews, "workspace_version": source_version})
            return {
                "review_wave": reviews, "review_version": source_version, "review_routes": routes,
                "review_query": " ".join(manifest.get("business_rules", []))[:4000] or "health validation",
            }
        role = ready[0]
        batch = engine.store.load_state(batch_id)
        emit("node_started", {"node": role})
        if batch.nodes[role].status != "succeeded":
            batch = engine._execute_node_with_retries(batch, role)
        status = batch.nodes[role].status
        emit("node_finished", {"node": role, "status": status})
        return {"completed": [*state["completed"], role], "generation_failed": status == "failed" and role != "test"}

    def after_step(state: GraphState):
        if state.get("review_wave"):
            return [
                Send("review_worker", {"role": role, "query": state["review_query"], "routes": state["review_routes"]})
                for role in state["review_wave"]
            ]
        return "verify" if state.get("generation_failed") or not Plan.model_validate(state["plan"]).ready(state["completed"]) else "step"

    def review_worker(job: ReviewJob):
        started = perf_counter()
        error = None
        try:
            findings, unresolved = collect_review(original, job)
        except (OSError, sqlite3.Error, SyntaxError) as exc:
            findings, unresolved = [], []
            error = type(exc).__name__
        result: ReviewResult = {"findings": findings, "unresolved_routes": unresolved,
                                "duration_ms": round((perf_counter() - started) * 1000), "error_type": error}
        return {"review_results": {job["role"]: result}}

    def join_reviews(state: GraphState):
        roles = state["review_wave"]
        ordered = [(role, state["review_results"][role]) for role in roles]
        changed = state["review_version"] != version(original)
        failed = changed or any(result["error_type"] for _, result in ordered)
        emit("subagent_wave_finished", {"nodes": roles, "workspace_version": state["review_version"],
                                         "status": "failed" if failed else "succeeded", "source_changed": changed})
        findings = []
        for role, result in ordered:
            citations = [{"path": row["path"], "lines": row["lines"]} for row in result["findings"]]
            emit("subagent_result", {"node": role, "citations": citations, "duration_ms": result["duration_ms"],
                                     "error_type": result["error_type"], "unresolved_routes": result["unresolved_routes"]})
            findings.extend({**row, "reviewer": role} for row in result["findings"])
        return {"completed": [*state["completed"], *roles], "review_wave": [], "generation_failed": failed,
                "review": [*state.get("review", []), *findings] if not failed else state.get("review", [])}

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
            "acceptance": report, "initial_acceptance": report, "initial_failure": not good,
            "completed_task": good, "test_report": test,
            "diagnostics": {"external": report["failures"], "test_summary": str(test.get("summary", ""))[-3500:],
                            "repairable": check.exit_code == 0 and (not check.accepted
                                or test.get("test_counts", {}).get("failed", 0) > 0)},
        }

    def after_verify(state: GraphState):
        diagnostics = state.get("diagnostics", {})
        return ("repair" if diagnostics.get("repairable") and not state.get("completed_task")
                and state.get("attempts", 0) < request.repair_limit
                and state.get("tool_attempts", 0) < request.tool_call_limit
                and getattr(engine.llm, "available", False) else "finish")

    def after_repair(state: GraphState):
        if request.require_approval and state.get("completed_task"):
            return "approve"
        return after_verify(state)

    def approve(state: GraphState):
        decision = interrupt({"candidate": state["candidate"], "attempt": state["attempts"]})
        if decision is not True:
            return {"completed_task": False, "acceptance": state.get("initial_acceptance", legacy_initial_acceptance)}
        return {}

    def repair(state: GraphState):
        iteration = state["attempts"] + 1
        diagnostics = state["diagnostics"]
        folder = workspace / "candidates" / str(iteration)
        candidate_store = FileStore(folder)
        receipt = folder / "receipt.json"
        if receipt.is_file():
            return candidate_store.read_json(receipt)
        gate = RepairToolGate(candidate_store, state.get("tool_attempts", 0), request, emit)
        candidate = candidate_store.output_batch_dir(batch_id)
        source = workspace / state["candidate"] if state.get("candidate") else original
        shutil.copytree(source, candidate, dirs_exist_ok=True)
        current_version = version(candidate)
        emit("repair_started", {"attempt": iteration, "workspace_version": current_version,
                                "diagnostics": diagnostics["external"]})
        update = {"attempts": iteration, "completed_task": False}
        try:
            if "apply_patch" not in gate.allowed:
                gate.authorize("apply_patch", "patch")
            query = json.dumps(diagnostics, ensure_ascii=False)[-3200:]
            context = search(candidate, query + " validation title", limit=3) if "search_repo" in gate.allowed else []
            read_choices = [name for name in ("read_file", "search_repo") if name in gate.allowed]
            observation = None
            if read_choices:
                read_call = engine.llm.generate_json(
                    system=f"Choose one permitted read-only code tool from {', '.join(read_choices)}. "
                           "read_file accepts a source path. search_repo accepts a query.",
                    user=json.dumps({"diagnostics": diagnostics, "retrieved": context}, ensure_ascii=False),
                    schema=ReadCall, metadata={"node_id": "code"},
                )
                observation, trace = gate.execute(read_call.name, "read", read, candidate, read_call)
                target = ({"path": read_call.argument} if read_call.name == "read_file"
                          else {"query_chars": len(read_call.argument)})
                emit("tool_finished", {**trace, **target})
            if gate.attempts >= gate.limit:
                gate.authorize("apply_patch", "patch")
            patch = engine.llm.generate_json(
                system="Make a localized edit to fix the implementation. Tests are frozen. Return exact old and new "
                       "text for existing application code and the expected workspace_version.",
                user=f"workspace_version={current_version}\n" + json.dumps({
                    "diagnostics": diagnostics, "observation": observation, "review": state.get("review", []),
                }, ensure_ascii=False),
                schema=PatchCall, metadata={"node_id": "code"},
            )
            diff, trace = gate.execute("apply_patch", "patch", apply_patch, candidate, patch)
            emit("tool_finished", {**trace, "attempt": iteration, "diff": diff[:9000]})
            fingerprint = version(candidate)
            if fingerprint in state["signatures"]:
                raise ValueError("Candidate repeats a previously tried source version")
            update["signatures"] = [*state["signatures"], fingerprint]
            candidate_store.write_text(folder / "repair.diff", diff)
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
        except ToolDenied as exc:
            emit("repair_rejected", {"attempt": iteration, "reason": str(exc)})
            update["diagnostics"] = {**diagnostics, "patch_error": str(exc),
                                     "repairable": "apply_patch" in gate.allowed and gate.attempts < gate.limit}
        except (ValueError, SyntaxError, ValidationError) as exc:
            emit("repair_rejected", {"attempt": iteration, "reason": str(exc)[:500]})
            update["diagnostics"] = {**diagnostics, "patch_error": str(exc)[:500]}
        except Exception as exc:
            emit("repair_rejected", {"attempt": iteration, "reason": type(exc).__name__})
            update["diagnostics"] = {**diagnostics, "repairable": False}
        update["tool_attempts"] = gate.attempts
        candidate_store.write_json(receipt, update)
        emit("repair_finished", {"attempt": iteration, "verified": update["completed_task"], "tool_attempts": gate.attempts})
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
                           ("review_worker", review_worker), ("join_reviews", join_reviews),
                           ("approve", approve), ("finish", finish)):
        builder.add_node(name, function)
    builder.add_edge(START, "plan")
    builder.add_edge("plan", "step")
    builder.add_conditional_edges("step", after_step, {"step": "step", "verify": "verify"})
    builder.add_edge("review_worker", "join_reviews")
    builder.add_conditional_edges("join_reviews", after_step, {"step": "step", "verify": "verify"})
    builder.add_conditional_edges("verify", after_verify, {"repair": "repair", "finish": "finish"})
    builder.add_conditional_edges("repair", after_repair, {"repair": "repair", "finish": "finish", "approve": "approve"})
    builder.add_edge("approve", "finish")
    builder.add_edge("finish", END)

    config = {"configurable": {"thread_id": batch_id}, "recursion_limit": 24, "max_concurrency": len(REVIEW_ROLES)}
    legacy_initial_acceptance = None
    with SqliteSaver.from_conn_string(str(workspace / "checkpoint.sqlite")) as saver:
        graph = builder.compile(checkpointer=saver)
        previous = graph.get_state(config)
        if approval is False and "initial_acceptance" not in previous.values:
            # Older checkpoint state only retained the current candidate's report.
            legacy_initial_acceptance = next((
                snapshot.values["acceptance"] for snapshot in graph.get_state_history(config)
                if snapshot.values.get("attempts") == 0 and "acceptance" in snapshot.values
            ), None)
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
    acceptance = Acceptance.model_validate(result["acceptance"]) if result.get("acceptance") else None
    return engine.store.load_state(batch_id), output, acceptance, result.get("initial_failure"), waiting
