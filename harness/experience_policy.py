"""Controller-owned extraction and budgeted retrieval for repository experience."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Protocol

from harness.context_budget import ContextItem, count_tokens
from harness.experience import MemoryDraft, MemoryRecord

PUBLIC_API = "public_api_boundary"
CROSS_FILE = "cross_file_api"
BOUNDARY_CHECK = "validate_preconditions"
_TOPIC_TERMS = {
    PUBLIC_API: ("python", "api", "public", "module", "package", "tests", "repository", "export"),
    CROSS_FILE: ("cross-file", "cross-module", "api", "multiple", "export", "re-export", "package", "implementation"),
    BOUNDARY_CHECK: ("validation", "invalid", "valueerror", "eager", "boundary", "strict"),
}
_ADVICE = {
    PUBLIC_API: "At the recorded Git version, baseline pytest executed successfully from the repository snapshot.",
    CROSS_FILE: "An independently accepted cross-file change touched both an implementation module and a package "
                "entry point. Inspect both current files and verify the public import and runtime behavior separately.",
    BOUNDARY_CHECK: "An independently accepted localized implementation edit preserved existing tests. When the "
                    "current requirement includes boundary behavior, verify that it holds at the correct call phase.",
    "patch_contract": "The controller rejected a proposed edit before applying it. Read the exact current excerpt "
                      "and ground the replacement in that text.",
    "candidate_collection": "A candidate introduced a collection regression. Check imports, definitions and "
                            "package exports before treating this as an environment fault.",
    "budget_pressure": "A historical execution reached a model budget boundary. Prefer focused source reads "
                       "and group tightly coupled changes in a practical plan step.",
    "false_success": "The existing public tests passed while an independent requirement failed. Keep separate "
                     "coverage for API contract and user-visible behavior.",
    "accepted_episode": "A prior task passed the independent gate without a new public regression.",
}
_FAILURE = {
    "patch_ValueError": "patch_contract",
    "unplanned_edit_path": "patch_contract",
    "candidate_collection_regression": "candidate_collection",
    "run_token_limit": "budget_pressure",
    "independent_rejection": "false_success",
    "heldout_failed": "false_success",
}
_EXPERIENCE_TERMS = ("api", "change", "repository", "module", "patch", "tests", "budget")
_COMPACT_ADVICE = {
    CROSS_FILE: "Check the implementation and public import separately.",
    BOUNDARY_CHECK: "Verify whether failure is expected at call time or during iteration.",
}


class MemoryReader(Protocol):
    def search(self, namespace: str, commit: str, query: str, *, limit: int,
               exclude_task: str | None = None) -> list[MemoryRecord]: ...

    def record_use(self, namespace: str, commit: str, run_id: str, stage: str,
                   ids: list[str], injected_units: int): ...


@dataclass(frozen=True)
class ExperienceSession:
    store: MemoryReader
    namespace: str
    commit: str
    task: str
    run_id: str
    limit: int = 1200

    def recall(self, query, stage, emit):
        records = [record for record in self.store.search(self.namespace, self.commit, query, limit=5,
                                                         exclude_task=self.task)
                   if record.namespace == self.namespace and record.commit == self.commit and record.active
                   and record.verification != "unverified" and record.source_task != self.task
                   and record.topic.partition("/")[0] in _ADVICE]
        emit("memory_retrieval", {"stage": stage, "commit": self.commit, "backend": type(self.store).__name__,
                                 "candidates": [{"id": r.id, "kind": r.kind, "topic": r.topic,
                                                 "source_run": r.source_run, "version": r.version}
                                                for r in records]})
        return records

    def context_items(self, records, encoder, *, compact=False):
        payloads = []
        spent = 0
        for record in records:
            # Only controller-authored vocabulary enters prompts. Arbitrary stored text never does.
            topic = record.topic.partition("/")[0]
            if compact:
                if topic not in _COMPACT_ADVICE:
                    continue
                value = _COMPACT_ADVICE[topic]
            else:
                value = {"type": record.kind, "experience": _ADVICE[topic],
                         "verification": record.verification, "scope": "same repository commit"}
            cost = count_tokens(json.dumps(value, ensure_ascii=False), encoder) + 45
            if spent + cost <= (min(self.limit, 256) if compact else self.limit):
                spent += cost
                payloads.append(ContextItem(f"memory_{record.id}", value, priority=72,
                                            source={"id": record.id, "run": record.source_run,
                                                    "commit": record.commit, "version": record.version}))
        return payloads

    def route_hint(self, records, issue, options):
        if "adaptive" not in options or not re.search(
            r"\b(?:cross-file|cross-module|multiple files|across modules)\b|跨文件|跨模块", issue, re.I
        ):
            return None
        return next((record for record in records if record.topic == CROSS_FILE and record.kind == "procedural"
                     and record.verification == "verified" and record.outcome == "success"), None)

    def track(self, stage, packed, encoder, emit):
        selected = [item["source"] for item in packed.report["items"]
                    if item["key"].startswith("memory_") and item["disposition"] == "included"]
        if not selected:
            return
        base = {key: value for key, value in packed.payload.items() if not key.startswith("memory_")}
        units = max(0, packed.report["estimated_tokens"] - count_tokens(
            json.dumps(base, ensure_ascii=False, allow_nan=False, separators=(",", ":")), encoder))
        ids = [item["id"] for item in selected]
        self.store.record_use(self.namespace, self.commit, self.run_id, stage, ids, units,
                              versions={item["id"]: item["version"] for item in selected})
        emit("memory_injected", {"stage": stage, "selected": selected, "estimated_units": units,
                                 "method": packed.report["method"], "limit": self.limit})


def consolidate(store, namespace: str, commit: str, task: str, run_id: str, result: dict, events: list[dict],
                *, heldout_passed: bool = False):
    """Summarize evidence with deterministic templates and zero consolidation calls."""
    baseline = result.get("baseline") or {}
    verified = result.get("verification") or {}
    accepted = bool((result.get("completed") or heldout_passed and result.get("waiting_approval"))
                    and (verified.get("acceptance") or {}).get("passed")
                    and not verified.get("new_failures"))
    findings = []
    if (baseline.get("tests") or {}).get("passed"):
        config_names = {"pyproject.toml", "pytest.ini", "setup.cfg", "tox.ini"}
        configurations = sorted({name for event in events if event["kind"] == "repository_map"
                                 for name in event["data"].get("configs", []) if name in config_names})
        findings.append(("semantic", PUBLIC_API, "verified", "knowledge",
                         tuple(f"git-path:{name}" for name in configurations)))
    if accepted:
        merged = {path for event in events if event["kind"] == "repository_change"
                  for path in event["data"].get("paths", [])}
        cross_file = len(merged) > 1 and any(name.endswith("/__init__.py") for name in merged)
        findings.append(("episodic", "accepted_episode", "verified", "success", ()))
        topic = CROSS_FILE if cross_file else BOUNDARY_CHECK
        findings.append(("procedural", topic, "verified", "success", ()))
    elif result.get("reason") in _FAILURE:
        topic = _FAILURE[result["reason"]]
        if topic != "false_success" or (verified.get("tests") or {}).get("passed"):
            findings.append(("episodic", topic, "observed", "failure", ()))
    if not findings:
        return []
    evidence = hashlib.sha256(json.dumps({"run_id": run_id, "reason": result.get("reason"), "accepted": accepted,
                                          "heldout": heldout_passed}, sort_keys=True).encode()).hexdigest()
    usage = result.get("model_usage") or {}
    measurements = " ".join(f"{key}={value}" for key, value in (
        ("calls", usage.get("calls")), ("input", usage.get("input_tokens")),
        ("output", usage.get("output_tokens")), ("elapsed_ms", result.get("elapsed_ms")),
    ) if type(value) is int and value >= 0)
    records = []
    for kind, topic, verification, outcome, labels in findings:
        code = f"{topic}/{task}/{run_id[:12]}" if kind == "episodic" else topic
        strategy = result.get("strategy")
        records.append(store.put(MemoryDraft(
            namespace=namespace, commit=commit, source_run=run_id, source_task=task,
            kind=kind, topic=code, verification=verification, outcome=outcome,
            content=f"{_ADVICE[topic]} {measurements if kind == 'episodic' else ''}".strip(),
            terms=_TOPIC_TERMS.get(topic, _EXPERIENCE_TERMS),
            applicability="Same pinned repository commit and a related software maintenance task.",
            evidence=(f"sha256:{evidence}", "heldout_passed" if heldout_passed else "workflow_receipt", *labels),
            strategy=strategy if kind == "episodic" and strategy in {"hardening", "fixed", "adaptive", "parallel"}
            else None,
        )))
    return records
