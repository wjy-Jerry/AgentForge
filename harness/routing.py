"""Budget-aware dispatch for the supported software generation engines."""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from app.adapters.llm import LLMError
from app.storage.file_store import FileStore
from harness.contracts import RunRequest
from harness.model_gateway import ModelBudgetExceeded

Strategy = Literal["hardening", "fixed", "adaptive", "parallel"]
MINIMUM = {"hardening": (5, 3), "fixed": (8, 3), "adaptive": (15, 5), "parallel": (20, 5)}


class RouteAdvice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    strategy: Strategy


def features(request: RunRequest, specification: bytes, wall: float, calls_left: int) -> dict:
    spec = specification.decode("utf-8", errors="replace").lower()
    dependencies = ("dependency", "depends on", "migration", "cross-file", "依赖", "跨文件", "多校区", "多模块")
    uncertainty = ("ambiguous", "uncertain", "clarify", "tbd", "歧义", "待定", "需要澄清")
    return {
        "task": request.task, "spec_bytes": len(specification),
        "dependency_signals": sum(term in spec for term in dependencies),
        "uncertainty_signals": sum(term in spec for term in uncertainty),
        "approval": request.require_approval, "source_context": bool(request.source_commit),
        "forced_parallel": request.parallel_reviews, "repair_demo": request.scenario == "repair_demo",
        "wall_seconds": int(wall), "model_calls_left": calls_left,
    }


def eligible(data: dict) -> list[Strategy]:
    force_adaptive = data["approval"] or data["source_context"] or data["repair_demo"]
    return [strategy for strategy, (seconds, calls) in MINIMUM.items()
            if data["wall_seconds"] >= seconds and data["model_calls_left"] >= calls
            and (not force_adaptive or strategy in ("adaptive", "parallel"))
            and (not data["forced_parallel"] or strategy == "parallel")]


def rule(data: dict, allowed: list[Strategy]) -> Strategy:
    if data["forced_parallel"] or data["dependency_signals"] >= 2:
        order = ("parallel", "adaptive", "fixed", "hardening")
    elif data["approval"] or data["source_context"] or data["repair_demo"] or data["uncertainty_signals"]:
        order = ("adaptive", "parallel", "fixed", "hardening")
    elif data["dependency_signals"] or data["spec_bytes"] >= 3000:
        order = ("fixed", "adaptive", "hardening", "parallel")
    else:
        order = ("hardening", "fixed", "adaptive", "parallel")
    return next(strategy for strategy in order if strategy in allowed)


def route(request, workspace: Path, emit, guard, specification: bytes, model, advisor, attempt):
    workspace.mkdir(parents=True, exist_ok=True)
    store = FileStore(workspace)
    state_path = workspace / "routing.json"
    state = store.read_json(state_path) if state_path.exists() else {"attempts": [], "pending": None}

    def available_calls():
        ledger = getattr(model, "ledger", None)
        return request.model_call_limit - (len(ledger.calls) if ledger is not None else 0)

    def current_features():
        return features(request, specification, guard(), available_calls())

    def finish(outcome, reason):
        emit("route_terminal", {"reason": reason, "attempts": len(state["attempts"])})
        return {**outcome, "route_attempts": state["attempts"], "route_terminal_reason": reason}

    while True:
        if state["pending"] is None:
            data = current_features()
            available = eligible(data)
            previous = state["attempts"]
            if previous and previous[-1]["completed"]:
                outcome = previous[-1]
                source = workspace / "routes" / str(outcome["attempt"]) / "application.zip"
                staged = workspace / ".route-package.tmp"
                try:
                    shutil.copyfile(source, staged)
                    guard()
                    os.replace(staged, workspace / "application.zip")
                finally:
                    staged.unlink(missing_ok=True)
                return finish(outcome, "accepted")
            if previous:
                # Fixed and linear use the same generation/retry nodes. Escalate directly to
                # the evidence-driven strategy, once, with a clean candidate workspace.
                if previous[-1]["strategy"] not in ("hardening", "fixed"):
                    return finish(previous[-1], "escalation_limit")
                if "adaptive" not in available:
                    return finish(previous[-1], "insufficient_escalation_budget")
                strategy, reason = "adaptive", "independent_rejection" if (
                    previous[-1]["pipeline_status"] == "succeeded") else "pipeline_failed"
            elif not available:
                return finish({"completed": False, "pipeline_status": "failed"}, "insufficient_initial_budget")
            else:
                strategy, reason = rule(data, available), "rule_selected"
                if request.routing_policy == "assisted":
                    reason = "advisor_unavailable"
                    if advisor is not None and data["model_calls_left"] > MINIMUM[strategy][1]:
                        try:
                            suggestion = RouteAdvice.model_validate(advisor.generate_json(
                                system="Select one execution strategy from the supplied eligible options. "
                                "Hardening is linear; fixed is a checkpointed sequence; adaptive repairs "
                                "from test evidence; parallel adds independent code and API reviews.",
                                user=json.dumps({"features": data, "eligible": available}),
                                schema=RouteAdvice, metadata={"node_id": "design", "purpose": "routing"},
                            ))
                            reason = "advisor_ineligible"
                            data = current_features()
                            available = eligible(data)
                            if suggestion.strategy in available:
                                strategy, reason = suggestion.strategy, "advisor_selected"
                        except ModelBudgetExceeded:
                            return finish({"completed": False, "pipeline_status": "failed"}, "model_budget_exhausted")
                        except (LLMError, ValidationError):
                            reason = "advisor_error"
                        data = current_features()
                        available = eligible(data)
                        if not available:
                            return finish({"completed": False, "pipeline_status": "failed"}, "insufficient_initial_budget")
                        if strategy not in available:
                            strategy, reason = rule(data, available), "advisor_budget_fallback"
            state["pending"] = {"strategy": strategy, "attempt": len(previous) + 1,
                                "policy": request.routing_policy, "reason": reason, "features": data}
            store.write_json(state_path, state)
            emit("route_decision", state["pending"])

        decision = state["pending"]
        strategy = decision["strategy"]
        target = workspace / "routes" / str(decision["attempt"])
        actual = request.model_copy(update={
            "engine": "adaptive" if strategy == "parallel" else strategy,
            "routing_policy": "rules", "parallel_reviews": strategy == "parallel",
        })
        outcome = attempt(actual, target)
        if outcome.get("waiting_approval"):
            return {**outcome, "route_attempts": state["attempts"], "route_pending": decision}
        outcome = {**outcome, "strategy": strategy, "attempt": decision["attempt"]}
        state["attempts"].append(outcome)
        state["pending"] = None
        store.write_json(state_path, state)
        emit("route_outcome", outcome)
