"""Bounded source selection for the focused repository workflow."""
from __future__ import annotations

import re

from harness.experience_policy import BOUNDARY_CHECK, CROSS_FILE

FOCUSED_CONTEXT_LIMIT = 6500


def compact_map(overview, hits):
    paths = dict.fromkeys(row["path"] for row in hits if "path" in row)
    by_path = {module["path"]: module for module in overview["modules"]}
    related = [by_path[path] for path in paths if path in by_path]
    dependencies = dict.fromkeys(target for module in related for target in module["imports"])
    return {
        "commit_sha": overview["commit_sha"], "files": overview["files"],
        "top_level": dict(list(overview["top_level"].items())[:12]),
        "tests": overview["tests"][:8], "configs": overview["configs"][:8],
        "modules": [*related, *(by_path[path] for path in dependencies if path in by_path and path not in paths)][:7],
        "test_entrypoint": overview["test_entrypoint"],
    }


def compact_observation(value, text_limit=1700):
    if not isinstance(value, dict) or not isinstance(value.get("text"), str):
        return value
    text = value["text"]
    prefix = text[:text_limit]
    if len(text) > text_limit:
        prefix = prefix.rsplit("\n", 1)[0] if "\n" in prefix else prefix
    result = {**value, "text": prefix, "truncated": value.get("truncated", False) or len(prefix) < len(text)}
    if len(prefix) < len(text) and isinstance(value.get("start"), int):
        result["end"] = value["start"] + max(0, len(prefix.splitlines()) - 1)
        if "lines" in result:
            result["lines"] = f"{result['start']}-{result['end']}"
    return result


def relevant_memory(records, issue, purpose):
    if purpose != "repository_plan":
        return []
    topics = experience_topics(issue)
    return [record for record in records if record.kind == "procedural" and record.verification == "verified"
            and record.topic in topics][:1]


def experience_topics(issue):
    signals = {
        CROSS_FILE: r"\b(?:cross-file|cross-module|re-export|public API)\b|跨文件|跨模块",
        BOUNDARY_CHECK: r"\b(?:eagerly|nonpositive|boundary|negative size)\b|边界|非正数",
    }
    return {topic for topic, pattern in signals.items() if re.search(pattern, issue, re.I)}


def select_auto_memory(records, issue):
    topics = experience_topics(issue)
    selected = {}
    for record in records:
        if (record.kind == "procedural" and record.verification == "verified"
                and record.outcome == "success" and record.topic in topics):
            selected.setdefault(record.topic, record)
    return list(selected.values())


def memory_fits(packed, reserve=256):
    return (packed.report["estimated_tokens"] + reserve <= packed.report["limit"] and all(
        item["disposition"] in {"pinned", "included"} for item in packed.report["items"]))
