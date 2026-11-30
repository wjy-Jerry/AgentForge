# Advanced software repair engine

`feat/advanced-repair-engine` starts at the verified performance commit `4867a74`. The stable recommendation remains `v1.0.0-rc1` at `65a117c`. The public distribution decision is recorded separately. [Release readiness](v1-release-readiness.md)

## Evidence and implementation

The review covered 36 Phase 5–8 execution rows, all ten v1.1 custom attempts, and the v1.1 official Flask prediction. The Phase 5–8 records show seven per-run reservation denials, three generic patch validation failures, one out-of-plan edit, one verification infrastructure failure, and one independent rejection among the non-success rows. In v1.1, two mini-swe-agent cells stopped at the next reservation, the refit variant reached its seven-request ceiling without a candidate, and one native `packaging` cell failed before verification. The prior official Flask prediction passed 50/50 regression tests and one of two required behavior checks. That instance remains a diagnostic case. [Historical audit entry point](../evaluation/v11_audit.py) · [v1.1 report](v11-performance.md)

| Failure pattern | Existing capability | Change |
| --- | --- | --- |
| Relevant files or lines lost to broad retrieval | Python AST, static imports, FTS5 and a compact repository map | Rank editable regions by bounded public traceback, named paths and symbols, structural and lexical evidence, and one-hop dependencies. Emit the source commit, lines, and ranking signals. |
| Candidate passed some checks yet missed the defect | Separate public and independent verification | Request an optional declarative probe before planning. Run it on the pinned baseline. Only an observed behavior mismatch makes the same immutable probe a candidate gate. Import, signature, harness, and runtime errors are classified separately. |
| Similar repair attempts preserved the initial bad strategy | Adaptive replan, pinned workspace versions, exact patch validation, and scoped same-step retries | A complex task can take one independent alternate branch from the pinned baseline after a failed candidate. Admission reserves time, tool calls, request slots, and checks remaining measured and shared provider resources. The first eligible candidate still needs independent checks and permission to publish. |
| Extra tool reads after changes unrelated to the requested file | Per-run cache with workspace-version keys | Use the file revision for file reads. Keep exact fresh reads for modified files and reuse unchanged evidence. Initial search remains pinned to the imported Git object. |

`fault_localization`, `reproduce_bug`, `candidate_limit`, and `repair_edit_in_place` are operator profile settings. Defaults preserve the low-cost path. Set `candidate_limit` to `2` to allow an alternate branch after a comparable failure. Candidate branches share `repair_limit`, tool limits, request limits, the model deadline, and any attached provider ledger. The current verified baseline, raw public evidence, and an immutable probe receipt are checkpointed. Only operator profile write roots are editable. Each candidate is placed in a separate snapshot and receives the existing independent acceptance. The extended evaluator grades all candidate snapshots in a multi-candidate run after generation has stopped, and the held-out scoring never changes which snapshot the controller selected.

The reproduction schema supports a public module-level Python function, bounded JSON arguments, a JSON result, or an allowlisted exception. The model supplies data and a fixed controller template builds the probe. The subprocess runs in the existing offline Docker sandbox using a separate read-only mount. A baseline mismatch is evidence for the proposed input/output case, with authority still provided by the operator's independent checks. Tests or general-purpose shell scripts are outside the probe schema. Agentless, SWE-agent, mini-swe-agent, OpenHands, and Aider informed the design. The runtime adds no dependency on those projects. The external comparator keeps the existing separately installed mini-swe-agent loop. [Pinned upstream research and trade-offs](advanced-repair-upstream.md)

## Offline experiments

The localization ablation used four prior development tasks across pinned `more-itertools` and `packaging`, five timings per cell and `K=3`. Recall is the fraction of labelled target paths present in the first three results. MRR is the reciprocal rank of the first target, averaged across the four tasks. These are finding and timing measurements, with no generation requests.

| Retrieval | Mean Recall@3 | MRR@3 | Median query time |
| --- | ---: | ---: | ---: |
| Structural AST | 0.917 | 0.875 | 8.16 ms |
| FTS5 | 0.542 | 0.750 | 17.41 ms |
| Fused localization | 0.917 | 1.000 | 24.47 ms |

The replay of a recorded Phase 5 public collection failure produced the same ranking and added a fault provenance signal. The small development sample supports inspecting ranked source before editing. It does not measure repair quality or generalization.

The injected controller fixture kept the task and scripted response logic fixed while changing the admissible candidate and request limits. The 8-request single-branch and alternate-branch cases both reached independent acceptance and approval after 6 scripted requests. The second branch started from a clean snapshot and left the first snapshot intact. At a 5-request cap, alternate admission was skipped and the fixture stopped before a second verified candidate. A real Docker probe on disposable fixture source recorded baseline `mismatch`, candidate `matched`, and missing dependency `import_error`. These rows measure controller behavior. They are separate from provider experiment results.

Two new custom tasks were frozen independently of the localization development set. On the pinned baselines, `packaging-name-newline` passed 52/52 public tests, 0/2 feedback tests and 2/7 held-out tests. The cross-file `itertools-run-starts` task passed 10,583/10,583 public tests, 0/2 feedback tests and 0/4 held-out tests. Both Docker preflights recorded real assertion failures with zero test errors. No solution has been generated for either task in this phase. [Frozen task definitions](../evaluation/advanced_tasks.py)

## Official SWE-bench Lite

WSL and official `swebench==4.1.0` graded two reference-only infrastructure controls using the isolated evaluator. Neither reference patch entered AgentForge. Both raw streams and assertion-level counts are retained separately from model inputs.

| Official instance | Required tests passed | Regression tests passed | Reference grader outcome |
| --- | ---: | ---: | --- |
| `pallets__flask-4992` | 1/1 | 18/18 | resolved |
| `pallets__flask-5063` | 2/2 | 54/54 | resolved |

No official AgentForge predictions were submitted this round. These reference controls establish two working grader environments. They are not a model resolved rate. The prior Flask diagnostic instance is excluded from the new study.

## Real-model budget and next eligible runs

The prior project ledgers contain 145 requests and 464,233 recorded tokens across Phase 5–8 and v1.1. CityU CSLab documents teaching and research use and tracking, and the available project records do not expose the credential's current authorization scope or remaining allocation. No provider request was made in this phase. There is no measured model success delta or new external Agent outcome.

The planned custom matrix freezes task commits, feedback and hidden assertions, model, image identity, and common sandbox limits. Native strategy comparisons hold the budget constant within each task and tier. The tight tier uses five requests and 22,000 Token, and the moderate tier uses eight requests and 32,000 Token. The optional mini-swe-agent comparator uses the same task and moderate-tier budgets. Supply global limits only after the provider allocation has been verified. Every provider request, including external adapters and structured-response retries, uses one durable ledger for this matrix. A separate official prediction experiment must also share that allocation before execution.

```sh
python -m evaluation.v11_audit /work /evidence/historical-audit.json
python -m evaluation.advanced_localization --more-itertools /repo/more-itertools --packaging /repo/packaging --historical-trace /work/phase5-live-cross.jsonl --output /evidence/localization.json
python -m evaluation.advanced_tasks --more-itertools /repo/more-itertools --packaging /repo/packaging --workspace /tmp --output /evidence/holdout-baselines.json
python -m evaluation.advanced_repair --more-itertools /repo/more-itertools --packaging /repo/packaging --include-mini
python -m pytest -q tests/test_repository_workflow.py tests/test_repository_reproduction.py tests/test_repository_localization.py tests/test_advanced_repair_evaluation.py
```

Keep the prepared schedules and all failures in the raw archive. Without independently replicated gains on the new tasks, the stable recommendation stays at v1.0 and the optimization changes remain experimental.

## Final regression

Windows passed 270 tests with six skips for Docker and symlinks. WSL ran 95 targeted tests with Docker and symlink coverage enabled, including the isolated reproduction and candidate verification paths. The local evidence archive preserves JUnit, official grader logs, task preflights, localization timings, and the public-fork verification record. The advanced branch remains local.
