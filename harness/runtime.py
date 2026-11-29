from __future__ import annotations

import shutil
import time
from math import ceil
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
from harness.sandbox import DockerExecutor, FixtureExecutor

Emit = Callable[[str, dict], None]


def spec_for(request: RunRequest) -> bytes:
    if request.spec is not None:
        return request.spec.encode("utf-8")
    if request.task == "records":
        return (ROOT_DIR / "samples" / "task_tracker.md").read_bytes()
    return next((ROOT_DIR / "problem").glob("试题成果验证*.md")).read_bytes()


class ScopedOrchestrator(Orchestrator):
    def __init__(self, store: FileStore, model, runner: ValidationRunner):
        super().__init__(store=store, llm=model)
        self.runner = runner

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


def resolve_model(request: RunRequest, emit: Emit, deadline: float):
    if request.mode == "fixture":
        return ScriptedRepairAdapter() if request.scenario == "repair_demo" else MockLLMAdapter()
    settings = get_settings()
    if not settings.has_openai_key or not all((settings.design_model, settings.code_model, settings.test_model)):
        raise ValueError("Model mode needs OPENAI_API_KEY, DESIGN_MODEL, CODE_MODEL and TEST_MODEL.")
    return MeteredAdapter(settings.model_copy(update={"llm_strict": True}), request.model_call_limit, emit, deadline)


def execute(
    request: RunRequest,
    workspace: Path,
    emit: Emit,
    *,
    sandbox: ValidationRunner | None = None,
    model=None,
):
    started = time.perf_counter()
    deadline = started + request.wall_time_seconds
    model = model if model is not None else resolve_model(request, emit, deadline)
    executor = sandbox if sandbox is not None else (
        DockerExecutor() if request.mode == "model" else FixtureExecutor()
    )
    if isinstance(executor, DockerExecutor) and not shutil.which(executor.executable):
        raise RuntimeError("Docker is required for isolated model execution.")

    def runner(command, cwd, timeout):
        remaining = deadline - time.perf_counter()
        if remaining <= 0:
            raise TimeoutError("Run time budget exhausted.")
        return executor(command, cwd, min(timeout, ceil(remaining)))

    store = FileStore(workspace)
    shutil.copytree(ROOT_DIR / "prompts", store.root_dir / "prompts", dirs_exist_ok=True)
    engine = ScopedOrchestrator(store, model, runner)
    pointer = workspace / "active-batch.json"
    if pointer.exists():
        batch = store.load_state(store.read_json(pointer)["batch_id"])
    else:
        sample = SAMPLE_FIXTURE_ID if request.mode == "fixture" and request.task == "vehicles" else None
        batch = engine.create_batch_from_bytes(filename="spec.md", content=spec_for(request), sample_fixture=sample)
        store.write_json(pointer, {"batch_id": batch.batch_id})
    adaptive_acceptance = None
    initial_failure = None
    if request.engine == "adaptive":
        from harness.adaptive import adaptive_pipeline
        batch, output, adaptive_acceptance, initial_failure = adaptive_pipeline(
            engine, batch.batch_id, workspace, request, emit
        )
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
    acceptance = adaptive_acceptance or (evaluate(request.task, output, runner) if (output / "src" / "api.py").is_file()
                  else Acceptance(expected=len(RECORDS if request.task == "records" else VEHICLES), exit_code=2))
    complete = batch.status == "succeeded" and acceptance.accepted
    emit("independent_acceptance", acceptance.model_dump() | {"accepted": acceptance.accepted})
    if complete:
        package = workspace / "application.zip"
        staged = package.with_suffix(".tmp")
        staged.write_bytes(application_package(output))
        staged.replace(package)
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
