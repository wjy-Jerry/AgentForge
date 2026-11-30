# Local advanced engineering experiments

These changes build on `cb4a50f`. Earlier advanced repair, localization, bounded alternate candidates, independent acceptance, typed patches and budget ledgers are retained. The focused pre-change suite passed 44 tests. New state regressions exercise a real worker process exit, SQLite claim recovery, approval pauses and idempotent replay.

## RetrievalForge integration

An operator profile can add `retrievalforge` with `base_url` (loopback HTTP and explicit port), `snapshot` (64 hex characters), `repository` (the manifest name), `dependencies` (name and exact release pairs), and `timeout_seconds`. The default profile uses local retrieval. External ranking is opt-in and the baseline snapshot must contain the exact Git commit and dependency set. AgentForge obtains text from its local Git object and verifies the file SHA-256 against the snapshot manifest. The response carries the remote snapshot and entity identifiers alongside locally verifiable provenance.

Keep both projects separately deployed. If cold startup can exceed the configured short deadline, warm RetrievalForge before launching a run. Failed, empty or mismatched external responses have a local search fallback. After a candidate edit, the baseline external ranking is skipped. Local ranked snippets from modified paths are omitted and explicit local reads use the candidate contents. This stage has no automatic candidate snapshot publishing. The real HTTP fixture uses Uvicorn, a pinned Git checkout and a deterministic encoder. It checks manifest scope and source evidence. It uses no LLM calls and says nothing about repair success rate.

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
