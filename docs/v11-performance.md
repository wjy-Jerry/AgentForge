# AgentForge performance and reliability study

The optimization branch is `feat/performance-optimization`, based on `v1.0.0-rc1` at `65a117c`. The primary real-model matrix ran at `5d60c5b`. The follow-up ran at `00e84a7` and the official single-call trial at `dc2852d`. The evidence archive contains the full commit hashes. The recommended stable version is `v1.0.0-rc1`. The native gains varied by repository, and the external adapter used more of its budget without completing the task.

## Failure evidence and decisions

`evaluation.v11_audit` reads the four Phase 5 execution reports and the Phase 6–8 run ledgers and per-run events. It records 36 live rows and 109 requests using 372,052 project-recorded tokens. The Phase 5 subset had 14 requests and 48,582 tokens from its run receipts. Phase 6–8 totals use their shared provider ledgers. These figures describe the available project records. CityU CSLab documents teaching and research use and per-user and per-team tracking. This session had no view of the account-wide usage, quota balance, or a published price. [CityU CSLab service description](https://cslab.cs.cityu.edu.hk/en/about-us)

| Observed failure | Engineering decision | Validation |
| --- | --- | --- |
| Phase 5 cross-file candidate broke test collection. A later run proposed a path outside the current DAG step. Phase 6 and 7 also recorded patch-contract failures. | Keep exact replacement, scoped paths, atomic batches, and independent tests. The opt-in `repair_edit_in_place` profile uses a structured code for a missing or ambiguous anchor, unchanged replacement, or stale version. It retries the same step using the existing repair allowance and leaves completed steps intact. | Scripted regression creates a missing anchor after a completed step, verifies one plan, one bounded retry, an unchanged prior step, and independent acceptance before approval. A real follow-up for this opt-in repair did not start after the global request limit was reached. |
| Both Phase 8 mini-swe-agent runs stopped at per-run reservation with measured consumption below their configured limit. Five Phase 6 failures had the same denial class. | Keep the conservative serialized UTF-8 plus framing bound, the output cap, and the authoritative SQLite reservation. Pack typed history with the current tool observations, summarize previous edit proposals by path, and reuse the adapter's exact request shape to trim history only when required. Record numeric denials and refits. | On `packaging`, both initial mini arms were denied. The refit arm made all seven permitted requests and never submitted a candidate. It recorded three refits, including a reduction from 11,475 to 3,563 escaped JSON bytes for one request. |
| Phase 7 memory added requests and input on the paired sample. Recalls during repair could reintroduce generic advice while current test evidence was available. | Add opt-in Auto using exact repository scope, verified successful procedures, explicit requirement signals, one result per eligible topic, compact advice capped at 256 context units, and a first-plan-only check after source context. | Offline tests cover positive injection, insufficient room, duplicate topics, and skipping injection on repair. The first real Auto cell had a gate defect described below. |
| Phase 8 focused context reduced input by 25.6% for one successful cross-file pair. | Retain legacy and focused as controls and measure task quality and requests alongside token usage on two repositories. | `chunked-exact` saved 36.3% of input with equal blind scores in this round. `packaging` did not replicate that result. |

The upstream mini-swe-agent loop was reused directly. OpenHands' condenser separates original and condensed context and Aider constructs a bounded symbol map. AgentForge already indexed Python AST and had no allowance for another summarization call, so the changes reuse its existing packer and exact source evidence. The comparison uses the pinned upstream loop with project typed tools. The result applies to that adapter configuration. [mini-swe-agent loop](https://github.com/SWE-agent/mini-swe-agent/blob/v2.4.6/src/minisweagent/agents/default.py) · [OpenHands condenser](https://github.com/OpenHands/software-agent-sdk/blob/main/openhands-sdk/openhands/sdk/context/condenser/llm_summarizing_condenser.py) · [Aider repository map](https://github.com/Aider-AI/aider/blob/main/aider/repomap.py)

## Custom tasks and real-model results

Every cell used `CS/DeepSeek-V4-Flash-FP8`, the same local Docker image, a per-task cap of seven model requests and 26,000 Token, a provider output cap of 2,048, 24 tool calls, one allowed repair, and a 170-second runtime budget. Runtime includes verification and blind grading when attempted. Initial ordering was shuffled within task blocks with local seed 111. Backend sampling reproducibility is unknown. The follow-up used the primary SQLite provider ledger under the same primary experiment lease. Request and Token limits were 36 and 110,000. Retries, all comparators, and the one-shot official prediction shared those limits. The session used **36 requests and 92,181 Token** with complete provider usage, comprising 85,961 input and 6,220 output. The request ceiling determined the end of real execution. The remaining 17,819 Token could not fund another request. Pricing was unconfigured.

The new custom task targets PyPA `packaging` 24.2 at `d8e3b31b734926ebbcaff654279f6855a73e052f`, under Apache-2.0 or BSD-2-Clause. It adds version comparison across `version.py` and `utils.py`. The pinned baseline passed 52 upstream checks in `tests/test_utils.py` and failed both feedback checks. Five separate blind checks cover version equivalence, epoch, post and dev releases, invalid strings, and preservation of equality. The grading code is outside the imported snapshot. The `more-itertools` controls use the same pinned commit and task specifications as earlier phases. [packaging 24.2 license](https://github.com/pypa/packaging/blob/24.2/LICENSE)

| Task | Variant | Blind score / outcome | Input | Output | Calls | Elapsed |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| packaging public versions | legacy | 5/5 | 9,874 | 974 | 3 | 29.12 s |
| packaging public versions | focused | patch-contract rejection before candidate | 9,887 | 1,267 | 5 | 22.11 s |
| packaging public versions | mini legacy | reservation denied before candidate | 10,556 | 177 | 4 | 10.17 s |
| packaging public versions | mini compact | reservation denied before candidate | 10,785 | 271 | 5 | 16.30 s |
| packaging public versions | mini compact + refit | loop limit before candidate | 17,949 | 332 | 7 | 14.70 s |
| chunked exact | legacy | 4/4 | 6,515 | 531 | 2 | 45.44 s |
| chunked exact | focused | 4/4 | 4,147 | 677 | 2 | 45.32 s |
| first or none | Memory Off | 3/3 | 4,240 | 576 | 2 | 40.55 s |
| first or none | Memory On | 3/3 | 4,963 | 601 | 3 | 52.80 s |
| first or none | initial Auto attempt | 3/3, zero memory was injected | 4,240 | 576 | 2 | 46.08 s |

Mini's legacy and compact cells were denied with 15,267 and 14,944 Token remaining in the respective per-task budgets. The full next reservations were 17,236 and 17,685. The refit arm ran under the same caps. The tool event chain shows 17 calls and zero candidates, so the larger usable budget improved opportunity and increased realized spend. Its results do not support a broad claim about stock mini-swe-agent or AgentForge superiority.

Focused context kept both arms at two requests on `chunked-exact`. Output increased from 531 to 677 and the measured elapsed times differed by 119 ms. `packaging` focused used 13 more input Token, two more requests, and had no eligible patch. Its original controller grouped the patch validation errors under `patch_ValueError`, so the exact rejection subtype was unavailable. This cell ran fewer verification jobs than its successful peer. Its lower wall-clock time does not establish a quality-adjusted speedup.

Memory On injected 336 estimated context units and used 723 more input Token and one additional request. All three recorded cells had the same blind score. The first Auto implementation mistakenly counted pinned items as dropped and produced a false context-pressure decision. Commit `b940d7b` corrected the gate. The patched Auto behavior was verified offline through the repository workflow, including a real frozen-scope retrieval fixture and no repeat on repair. `memory_auto_revised` and `focused_repair` were scheduled for follow-up and no real rows were created because the comparator left one request, below the two-call minimum for these tasks. Memory remains disabled by default.

## Reproduction

The evidence archive includes manifests, attempt exports, metadata-only traces, provider reservations, test receipts, and the frozen Phase 7 training snapshot. Attempt and failure IDs remain available. Candidate success means a staged patch that passed blind grading while held for approval. No production approval was granted during the experiment.

Use WSL or Linux with the dependencies and local runner configured in the [repository workflow guide](phase5-repository-agent.md). Create the `packaging` checkout with `git clone --depth 1 --branch 24.2 https://github.com/pypa/packaging.git`. The `more-itertools` checkout needs the commit listed in the manifest. The external run needs the optional `mini-swe-agent==2.4.6` installed alongside the normal runtime. Set the three model roles to the same authorized model and place credentials in environment variables or a local ignored `.env`.

```sh
python -m evaluation.v11_audit /path/to/prior-phase-exports /path/to/historical-audit.json
python -m evaluation.v11 --more-itertools /repo/more-itertools --packaging /repo/packaging --snapshot /evidence/memory-snapshot.json --output /evidence/primary --seed 111
python -m evaluation.v11 --more-itertools /repo/more-itertools --packaging /repo/packaging --snapshot /evidence/memory-snapshot.json --output /evidence/followup --follow-up /evidence/primary --seed 111
```

Use the primary and follow-up code commits listed above to reproduce the recorded configuration, including the initial Auto defect. A fresh experiment on the current branch uses the corrected gating logic. Experiment manifests reject changes to a resumed study. The `--limit` option caps newly scheduled cells in a run while the shared ledger continues to enforce provider limits. Model requests are not replayed from completed attempts.

## Official SWE-bench Lite trial

Installed `swebench==4.1.0` in WSL and loaded the official Lite test split. A shared-drive dependency install left runtime imports missing, so the successful installation used an isolated WSL-native target. The selected task was `pallets__flask-4045` at `d8c37f43724cd9fb0870f77877b7c4c7e38a19e0` under Flask's BSD-3-Clause license. The other listed candidate task IDs were preflight options. One official prediction was attempted before the shared model request ceiling was reached. [Official harness guide](https://www.swebench.com/SWE-bench/guides/evaluation/) · [Flask task provenance](https://github.com/pallets/flask/pull/4045) · [License at the pinned commit](https://github.com/pallets/flask/blob/d8c37f43724cd9fb0870f77877b7c4c7e38a19e0/LICENSE.rst)

| Official instance | Patch | FAIL_TO_PASS | PASS_TO_PASS | Resolved |
| --- | --- | ---: | ---: | --- |
| `pallets__flask-4045` | upstream gold infrastructure control | 2/2 | 50/50 | yes |
| `pallets__flask-4045` | AgentForge blinded one-shot | 1/2 | 50/50 | **no** |

The model had access to the public problem statement and pinned source excerpts. The generation entry point validates the digest of the three-field issue export. The gold patch and official tests were held by the grading process. One request used 2,805 input and 238 output Token. The official harness applied the candidate patch successfully. Model output rejected dots in a blueprint name but missed the dotted custom endpoint assertion. This is a 0/1 resolved result for a constrained single-call trial. The report does not extrapolate it to a Lite leaderboard score or a full repository-agent run.

Use the real-account study ledger for this separate inference and keep the official grading data outside the prompt inputs. The wrapper keeps the official image, evaluation script, and report parser, and starts the candidate container with networking disabled, capabilities dropped, and process, CPU, and memory limits. The upstream tests and generated report are retained in the `swe-bench/` section of the archive.

```sh
git init /repo/flask
git -C /repo/flask fetch --depth 1 https://github.com/pallets/flask.git d8c37f43724cd9fb0870f77877b7c4c7e38a19e0
python -m evaluation.v11_swebench --source /repo/flask --problem /evidence/flask-4045-problem.json --primary /evidence/primary --output /evidence/flask-prediction
python -m evaluation.v11_swebench_grade --dataset_name SWE-bench/SWE-bench_Lite --split test --instance_ids pallets__flask-4045 --predictions_path /evidence/flask-prediction/predictions.jsonl --max_workers 1 --timeout 60 --cache_level instance --run_id agentforge-v11-blind-one-shot
```

The `--predictions_path gold` setting in the upstream CLI provides the separate infrastructure control. The gold control completed scoring and persisted its per-instance result before the enclosing command timed out in image cleanup. Do not feed reference patches or grader outputs into the prediction process. Regrading the saved predictions uses zero provider calls.

## Regression and delivery

Windows full regression passed **233 tests with 5 skips**. WSL ran **76 targeted tests** with the Docker integrations and symlink case enabled. The first WSL pass exposed three fixture subprocess failures when dependencies were available only through the parent process's `PYTHONPATH`. An isolated WSL Python environment supplied installed dependencies to the deliberately environment-filtered subprocesses. All 76 targeted checks then passed. Both WSL attempts are in the archive. The production React build passed.

The source commits, all real outcomes, raw SWE-bench assertion logs, and JUnit reports are in the local evidence archive. No v1.1 tag was created. The evidence supports the same-step recovery mechanism in controlled tests and a wider usable external call budget. The measured task quality and resource tradeoffs support keeping v1.0 as the stable recommendation.
