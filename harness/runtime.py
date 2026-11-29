from __future__ import annotations

import shutil
import time
from uuid import uuid4
from collections.abc import Callable
from pathlib import Path
from typing import TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph

from app.adapters.llm import MockLLMAdapter
from app.config import ROOT_DIR, get_settings
from app.demo_fixtures import SAMPLE_FIXTURE_ID
from app.orchestrator.engine import Orchestrator
from app.orchestrator.state import NodeId
from app.storage.file_store import FileStore
from app.storage.package import application_package
from app.validators.artifacts import CodeValidator, TestValidator, ValidationRunner
from harness.acceptance import RECORDS, VEHICLES, evaluate
from harness.contracts import Acceptance, RunRequest
from harness.fixtures import ScriptedRepairAdapter
from harness.model_gateway import MeteredAdapter
from harness.sandbox import DockerExecutor, FixtureExecutor, RunCancelled

Emit = Callable[[str, dict], None]


def spec_for(request: RunRequest) -> bytes:
    if request.spec is not None:
        return request.spec.encode("utf-8")
    if request.task == "records":
        return (ROOT_DIR / "samples" / "task_tracker.md").read_bytes()
    return next((ROOT_DIR / "problem").glob("试题成果验证*.md")).read_bytes()


class ScopedOrchestrator(Orchestrator):
    def __init__(self, store: FileStore, model, runner: ValidationRunner, *, guard: Callable[[], float] | None = None):
        super().__init__(store=store, llm=model)
        self.runner = runner
        self.guard = guard

    def _execute_node_once(self, state, node_id, *, retry_feedback=None):
        if self.guard is not None:
            self.guard()
        state = super()._execute_node_once(state, node_id, retry_feedback=retry_feedback)
        if self.guard is not None:
            self.guard()
        return state

    def _validator_for(self, node_id: NodeId):
        if node_id == "code":
            return CodeValidator(self.store, self.runner)
        if node_id == "test":
            return TestValidator(self.store, self.runner)
        return super()._validator_for(node_id)


class PipelineState(TypedDict, total=False):
    batch_id: str
    failed_node: str | None


def fixed_pipeline(engine: ScopedOrchestrator, batch_id: str, checkpoint: Path, emit: Emit):
    def step(node: NodeId):
        def execute(state: PipelineState):
            batch = engine.store.load_state(state["batch_id"])
            current = batch.nodes[node]
            if current.status != "succeeded":
                emit("node_started", {"node": node})
                engine._execute_node_with_retries(batch, node)
                if node == "test" and current.status == "failed":
                    engine._maybe_repair(batch)
                emit("node_finished", {"node": node, "status": current.status, "duration_ms": current.duration_ms})
            return {"failed_node": node if current.status == "failed" else None}

        return execute

    def finish(state: PipelineState):
        engine._finish(engine.store.load_state(state["batch_id"]), failed_node=state.get("failed_node"))
        return {}

    def route(state: PipelineState):
        return "finish" if state.get("failed_node") else "next"

    builder = StateGraph(PipelineState)
    for node in ("design", "code", "test"):
        builder.add_node(node, step(node))
    builder.add_node("finish", finish)
    builder.add_edge(START, "design")
    builder.add_conditional_edges("design", route, {"finish": "finish", "next": "code"})
    builder.add_conditional_edges("code", route, {"finish": "finish", "next": "test"})
    builder.add_edge("test", "finish")
    builder.add_edge("finish", END)
    config = {"configurable": {"thread_id": batch_id}}
    with SqliteSaver.from_conn_string(str(checkpoint)) as saver:
        graph = builder.compile(checkpointer=saver)
        previous = graph.get_state(config)
        if not previous.values:
            graph.invoke({"batch_id": batch_id}, config)
        elif previous.next:
            graph.invoke(None, config)
    return engine.store.load_state(batch_id)


def resolve_model(request: RunRequest, emit: Emit, deadline: float, history):
    if request.mode == "fixture":
        return ScriptedRepairAdapter() if request.scenario == "repair_demo" else MockLLMAdapter()
    settings = get_settings()
    if not settings.has_openai_key or not all((settings.design_model, settings.code_model, settings.test_model)):
        raise ValueError("Model mode needs OPENAI_API_KEY, DESIGN_MODEL, CODE_MODEL and TEST_MODEL.")
    return MeteredAdapter(settings.model_copy(update={"llm_strict": True}), request.model_call_limit, emit, deadline, history,
                          token_limit=request.model_token_limit, cost_limit=request.model_cost_limit_usd)


def execute(
    request: RunRequest,
    workspace: Path,
    emit: Emit,
    *,
    sandbox: ValidationRunner | None = None,
    model=None,
    remaining_seconds: float | None = None,
    cancelled: Callable[[], bool] | None = None,
    model_history=(),
    approval: bool | None = None,
    specification: bytes | None = None,
    routing_advisor=None,
    knowledge_database: Path | None = None,
):
    started = time.perf_counter()
    if remaining_seconds is not None and remaining_seconds <= 0:
        raise TimeoutError("Run time budget exhausted before execution.")
    workspace = workspace.resolve()
    deadline = started + (request.wall_time_seconds if remaining_seconds is None else remaining_seconds)
    notify = emit

    def guard():
        if cancelled and cancelled():
            raise RunCancelled("Run was cancelled.")
        remaining = deadline - time.perf_counter()
        if remaining <= 0:
            raise TimeoutError("Run time budget exhausted.")
        return remaining

    def emit(kind, payload):
        # Record incurred provider usage even when the run stopped during the call.
        if kind != "model_call":
            guard()
        notify(kind, payload)
        guard()

    guard()
    model = model if model is not None else resolve_model(request, emit, deadline, model_history)
    if request.engine == "auto":
        from harness.routing import route

        content = spec_for(request) if specification is None else specification

        def attempt(selected, target):
            return execute(selected, target, emit, sandbox=sandbox, model=model,
                           remaining_seconds=guard(), cancelled=cancelled, approval=approval,
                           specification=content, knowledge_database=workspace.parent / "knowledge.sqlite")

        advisor = routing_advisor if routing_advisor is not None else model if request.mode == "model" else None
        result = route(request, workspace, emit, guard, content, model, advisor, attempt)
        return {**result, "elapsed_ms": round((time.perf_counter() - started) * 1000),
                "model_usage": model.usage() if isinstance(model, MeteredAdapter) else None}
    executor = sandbox if sandbox is not None else (
        DockerExecutor(cancelled=cancelled) if request.mode == "model" else FixtureExecutor(cancelled)
    )
    if isinstance(executor, DockerExecutor):
        guard()
        emit("sandbox_ready", {"backend": "docker", "image_id": executor.probe()})

    def run_bounded(profile, operation, timeout):
        guard()
        trace = {"span_id": uuid4().hex, "profile": profile}
        notify("execution_started", trace)
        begin = time.perf_counter()
        try:
            outcome = operation(min(timeout, guard()))
            guard()
        except Exception as error:
            trace = {**trace, "error_class": type(error).__name__}
            raise
        else:
            trace = {**trace, "exit_code": outcome.returncode}
            return outcome
        finally:
            notify("execution_finished", {**trace, "duration_ms": round((time.perf_counter() - begin) * 1000)})

    def runner(command, cwd, timeout):
        if command[1:3] == ["-m", "pytest"]:
            profile = "generated_tests"
        elif command[1:3] == ["-I", "-c"] or (
            len(command) > 2 and command[1] == "-c" and command[2].startswith("checks = ")
        ):
            profile = "acceptance"
        else:
            profile = "startup"
        return run_bounded(profile, lambda limit: executor(command, cwd, limit), timeout)

    observe = getattr(executor, "observe", None)
    if callable(observe):
        def observe_bounded(cwd, requests, timeout):
            return run_bounded("acceptance", lambda limit: observe(cwd, requests, limit), timeout)

        runner.observe = observe_bounded

    guard()
    store = FileStore(workspace)
    shutil.copytree(ROOT_DIR / "prompts", store.root_dir / "prompts", dirs_exist_ok=True)
    engine = ScopedOrchestrator(store, model, runner, guard=guard)
    pointer = workspace / "active-batch.json"
    if pointer.exists():
        batch = store.load_state(store.read_json(pointer)["batch_id"])
    else:
        sample = SAMPLE_FIXTURE_ID if request.mode == "fixture" and request.task == "vehicles" else None
        content = spec_for(request) if specification is None else specification
        batch = engine.create_batch_from_bytes(filename="spec.md", content=content, sample_fixture=sample)
        store.write_json(pointer, {"batch_id": batch.batch_id})
    guard()
    adaptive_acceptance = None
    initial_failure = None
    if request.engine == "adaptive":
        from harness.adaptive import adaptive_pipeline
        from harness.knowledge import CodeKnowledge
        knowledge = CodeKnowledge(knowledge_database or workspace.parent / "knowledge.sqlite") if request.source_commit else None
        batch, output, adaptive_acceptance, initial_failure, waiting = adaptive_pipeline(
            engine, batch.batch_id, workspace, request, emit, knowledge, approval
        )
        if waiting:
            guard()
            return {"completed": False, "waiting_approval": True, "batch_id": batch.batch_id,
                    "acceptance": adaptive_acceptance.model_dump(), "pipeline_status": "paused",
                    "model_usage": model.usage() if isinstance(model, MeteredAdapter) else None}
    elif request.engine == "fixed":
        batch = fixed_pipeline(engine, batch.batch_id, workspace / "checkpoint.sqlite", emit)
    elif request.engine == "hardening":
        if batch.status in {"queued", "succeeded"}:
            batch = engine.run_batch(batch.batch_id)
        elif batch.status == "running":
            # The linear engine cannot resume an in-flight side effect.
            raise RuntimeError("Interrupted linear batch needs a new run.")
    else:
        raise ValueError("Unknown engine")
    if request.engine != "adaptive":
        output = store.output_batch_dir(batch.batch_id)
    tests = batch.nodes["test"].quality_check_result
    if adaptive_acceptance is not None:
        acceptance = adaptive_acceptance
    elif request.engine != "adaptive" and (output / "src" / "api.py").is_file():
        acceptance = evaluate(request.task, output, runner)
    else:
        acceptance = Acceptance(expected=len(RECORDS if request.task == "records" else VEHICLES), exit_code=2)
    complete = batch.status == "succeeded" and acceptance.accepted
    emit("independent_acceptance", acceptance.model_dump() | {"accepted": acceptance.accepted})
    if complete:
        package = workspace / "application.zip"
        staged = package.with_suffix(".tmp")
        try:
            staged.write_bytes(application_package(output))
            guard()
            if request.engine == "adaptive" and request.source_commit:
                knowledge.remember(request.source_commit, request.task, workspace.name, acceptance.model_dump())
            guard()
            staged.replace(package)
        finally:
            staged.unlink(missing_ok=True)
    return {
        "batch_id": batch.batch_id,
        "pipeline_status": batch.status,
        "completed": complete,
        "acceptance": acceptance.model_dump(),
        "elapsed_ms": round((time.perf_counter() - started) * 1000),
        "generation_ms": sum(node.duration_ms or 0 for node in batch.nodes.values()),
        "repair_attempts": batch.repair_attempts,
        "initial_failure": initial_failure,
        "generated_tests": tests.get("test_counts"),
        "coverage": tests.get("coverage_pct"),
        "model_usage": model.usage() if isinstance(model, MeteredAdapter) else None,
        "artifact": "application.zip" if complete else None,
    }
