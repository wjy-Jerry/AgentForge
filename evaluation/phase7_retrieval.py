"""Check the actual frozen catalogs for relevant retrieval and scope leakage."""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from evaluation.phase7 import LangGraphExperience, TARGET_TASKS
from evaluation.phase6_registry import UPSTREAM_COMMIT
from harness.experience import ExperienceStore, memory_namespace
from harness.memory_langgraph import LangGraphCatalog


def run(study: Path, repeat=7):
    manifest = json.loads((study / "manifest.json").read_text(encoding="utf-8"))
    namespace = manifest["namespace"]
    store = ExperienceStore(study / "training-memory.sqlite")
    vendor = LangGraphExperience(LangGraphCatalog(study / "langgraph-snapshot.sqlite"),
                                 (namespace, UPSTREAM_COMMIT), store)
    controls = [
        (task, inquiry, namespace, UPSTREAM_COMMIT, task) for task, (_, inquiry) in TARGET_TASKS.items()
    ] + [
        ("unrelated", "orbital spectrograph polarimetry", namespace, UPSTREAM_COMMIT, None),
        ("stale-git", "Cross-file API change", namespace, "d" * 40, None),
        ("other-tenant", "Cross-file API change", memory_namespace("unrelated", "more-itertools"), UPSTREAM_COMMIT, None),
    ]
    result = []
    for method, backend in (("fts5", store), ("langgraph_lexical", vendor)):
        for probe, query, scope, commit, exclusion in controls:
            for attempt in range(1, repeat + 1):
                start = time.perf_counter_ns()
                entries = backend.search(scope, commit, query, limit=5, exclude_task=exclusion)
                result.append({"method": method, "query_id": probe, "repeat": attempt,
                               "elapsed_us": (time.perf_counter_ns() - start) / 1000,
                               "ids": [row.id for row in entries], "topics": [row.topic for row in entries]})
    return {"schema": "memory-retrieval-controls-v1", "rows": result}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--study", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    arguments = parser.parse_args()
    result = run(arguments.study)
    arguments.output.write_text(json.dumps(result, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
