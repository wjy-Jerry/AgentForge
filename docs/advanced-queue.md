# Local advanced engineering experiments

These changes build on `cb4a50f`. Earlier advanced repair, localization, bounded alternate candidates, independent acceptance, typed patches and budget ledgers are retained. The focused pre-change suite passed 44 tests. New state regressions exercise a real worker process exit, SQLite claim recovery, approval pauses and idempotent replay.

## RetrievalForge integration

An operator profile can add `retrievalforge` with `base_url` (loopback HTTP and explicit port), `snapshot` (64 hex characters), `repository` (the manifest name), `dependencies` (name and exact release pairs), and `timeout_seconds`. The default profile uses local retrieval. External ranking is opt-in and the baseline snapshot must contain the exact Git commit and dependency set. AgentForge obtains text from its local Git object and verifies the file SHA-256 against the snapshot manifest. The response carries the remote snapshot and entity identifiers alongside locally verifiable provenance.

Keep both projects separately deployed. If cold startup can exceed the configured short deadline, warm RetrievalForge before launching a run. Failed, empty or mismatched external responses have a local search fallback. After a candidate edit, the baseline external ranking is skipped. Local ranked snippets from modified paths are omitted and explicit local reads use the candidate contents. Operators may deliberately stage a candidate Git commit under the RetrievalForge input root and publish it with the previous snapshot as parent. The client accepts its new snapshot only after checking its Git commit and dependency releases. This operation is explicit, outside the automatic repair loop.

`evaluation.rf_context_comparison` compares native, exact dense, Hybrid, adaptive and no-retrieval arms on a common pinned task, with the original context packer and common limit. Its per-task manifest accepts `repository`, `commit`, `query`, `binding`, and optional `expected_paths`. Supply `candidate_source_path` and `package_sources` only to register a staged candidate before comparison. RetrievalForge must enable its experimental search gate for dense and adaptive. The real Uvicorn fixture uses a deterministic encoder. It checks all five arms, candidate rebinding and old snapshot isolation. It uses no LLM calls and says nothing about repair success rate.

## Official SWE-bench Lite data boundary

`evaluation.swe_lite_manifest` consumes the cached official test split in Arrow format. It retains only the task ID, repository, pinned base, version and problem statement. Six deterministic tasks from each of four repositories produce eight development tasks and 16 holdout tasks. Answers and official tests remain with the scorer. The prediction exporter creates standard JSONL from candidate patch files without opening the original dataset.

```sh
python -m evaluation.swe_lite_manifest select --arrow /path/to/swe-bench_lite-test.arrow \
  --revision DATASET_COMMIT --output blinded.json
python -m evaluation.swe_lite_manifest export --manifest blinded.json --patches /isolated/candidates \
  --arm native --output predictions.jsonl
python -m evaluation.v11_swebench_grade --help
```

The existing `swebench==4.1.0` scorer and restrictions are unchanged. Two historical reference-only Docker controls are available, with separate Docker runs still required for this new manifest. The offline verification results and any new model outcomes are tracked separately.

## V2 controlled comparisons

`workflow_backend` selects the repository scheduler. `context_allocation: balanced` interleaves optional evidence groups after the controller inputs. `repair_admission: budgeted` checks that enough resources remain for a replan and a verification round. Its estimate can be conservative on fast workloads. All are optional, and default profile revisions remain compatible. The operator profile defaults to the existing priority allocator and fixed repair admission.

The actual loopback fixture covers LangGraph and Native with FTS5 or RetrievalForge Hybrid and the Native/Adaptive arm. It uses one seeded Git fixture, a deterministic encoder and scripted test results. It also checks rebinding after a deliberate candidate Git commit. Use the dispatch microbenchmark to isolate scheduling and SQLite costs from that test fixture.

```sh
PYTHONPATH=".:$RETRIEVALFORGE_SRC" python -m pytest -o junit_family=xunit1 -q tests/test_retrievalforge_loopback.py
python -m evaluation.runtime_benchmark runtime-raw.json
python -S -m evaluation.v2_study_plan blinded.json study-envelope.json
```

The budget planner validates the blinded manifest and reports the resource envelope for A–E. It contacts no provider and invokes no grader. Use separate development and holdout budgets, pin the same model revision within paired comparisons, and account for missing candidate predictions in the original denominator. Keep scorer data out of the model and repository snapshot roots.
