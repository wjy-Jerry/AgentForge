# AgentForge final integration release

## Provenance

Phase 8 starts at `phase7-rc1@87f6c8b` on `feat/harness-final-integration`. It retains the Phase 5 repository pipeline, the Phase 6 shared provider ledger and blind evaluation, and the Phase 7 scoped memory and read-only control traces. The earlier results remain in their original reports and raw records.

Phase 6 had five run-level budget stops, two publicly passing candidates that failed the blind requirements, and an ungraded L3 task. Phase 7 showed higher token use and worse realized outcomes in the two paired FTS5 memory cells. Phase 8 therefore keeps rule routing and independent acceptance, with memory disabled by default.

## Implementation and upstream boundaries

| Area | Release implementation |
| --- | --- |
| Repository map | File-level Git provenance and native Python AST remain the source of truth. Focused planning keeps ranked excerpts and direct import neighbors in a smaller serialized context. The edit step locates a symbol in the current writable file and keeps the exact source lines needed to anchor a replacement. |
| Context and tool reuse | Focused mode prefers current-step evidence, drops overlapping observations and snippets unrelated to the current write set, and keeps repository cache entries run-local. Reads from mutable candidate state are keyed by candidate version. Candidate writes, tests, and verification are never served from this cache. |
| Runtime | The focused path stops on a no-op edit or a previously verified candidate version. Localized edits, immutable baseline, offline execution, approval and the independent grader remain mandatory. The `legacy` profile is the within-release context control. |
| Memory | When explicitly enabled, the planner receives at most one verified procedural entry with a matching task signal. Historical text cannot expand permissions and does not replace pinned current source. Retrieval and gating are observable, and the experimental table below keeps memory off in all arms. |
| External agent | The official mini-swe-agent 2.4.6 `DefaultAgent` drives the comparison. The adapter replaces its usual provider and shell paths with the existing metered model gateway and typed read/search/edit/submit operations. The independent grader and approval boundary are controller-owned. |

The [open-source integration and license record](phase8-components.md) distinguishes imported packages, isolated compatibility probes, architecture references, and components reviewed without adoption. The Tree-sitter microprobe and OpenTelemetry API probe are usability evidence only. No telemetry exporter or separate inference gateway is activated.

## Reproduce the final comparison

The study uses [more-itertools v10.8.0](https://github.com/more-itertools/more-itertools/tree/v10.8.0) at Git commit
`8c1a6ef241b51ff055e89219f050ccf4f15f37f6`, under MIT. It compares a simple eager validation fix and a cross-file public API task. The focused/legacy pair and the external arm share requirements and both frozen independent graders from Phase 6. Provider requests go to the same configured DeepSeek model. In this environment WSL hosts Docker. Candidate code runs offline as a constrained container user, and the external adapter has no shell operation.

Each cell is run once. Global limits are 40 actual requests and 120,000 combined input/output tokens. Per cell, the maxima are 7 requests, 26,000 tokens, 24 tool calls, 170 seconds, one repair, and 2,048 completion tokens per request. The grader has a separate timeout. Focused mode also reduces its effective context maximum to 6,500 units. The legacy and external paths retain the shared 11,000-unit ceiling. The external loop's action and prompt format differ from AgentForge's DAG, so their update counts and latency are descriptive.

```sh
git clone --depth 1 --branch v10.8.0 https://github.com/more-itertools/more-itertools.git ../phase5-more-itertools
python -m pip install -r requirements.txt
python -m pip install --no-deps --target ../phase8-mini-core -r requirements-phase8-external.txt
export PYTHONPATH="../phase8-mini-core${PYTHONPATH:+:$PYTHONPATH}"
docker build -f infra/runner.Dockerfile -t agent-harness-runner:local .
python -m harness.doctor --require-docker
python -m evaluation.phase8 --repository ../phase5-more-itertools --output ../phase8-eval --seed 818
```

Run commands from the AgentForge root. Keep the configured provider key in local environment or ignored `.env`. The evaluator demands clean committed source. On a Windows-mounted Git checkout, the recorded WSL script scopes Git ownership and file mode/line-ending settings to that process. It prepends the tested wheel target and Linux MarkupSafe wheel to the existing Linux environment. Rerunning the same command on the same pinned manifest resumes unfinished cells under the original budget. A new result directory starts a new ledger and requires a separate spending decision.

The external dependency is optional and absent from the production worker. A failed preflight is an explicit blocked row. Every attempted result, candidate verdict, provider reservation, and event remains in the exported files. Evaluation candidates stay pending approval. These are custom paired tasks, not official SWE-bench scores.

## Live console evidence

The local browser used built React and the actual FastAPI process. An offline adaptive fixture repaired once, passed 3/3 independent checks, and paused for approval with a durable SQLite checkpoint. Download returned 404 before approval. A newly started worker resumed the checkpoint after approval and the archive returned 200. The demo used no model requests.

![A checked repair paused for approval](release-assets/AgentForge-checkpoint-approval.png)

The second screenshot displays two genuine procedural memory records and the earlier Phase 7 comparison sourced from authenticated API reads. The benchmark tab replays recorded Phase 3 fixture evidence. The demo did not rerun those studies.

[Recorded memory and experiment view](release-assets/AgentForge-memory-evidence.png)

## Final measured results

Online source `0305b53a1c619016998aadf2779e7a81a6efd781` ran with the school model
`CS/DeepSeek-V4-Flash-FP8` and Docker image
`sha256:49700b5c61c879388647bb03ee67becfb75df5c5e70840eb42c5d7f0e8290338`.

| Task | Arm | Blind result | Requests | Input / output tokens | Wall seconds |
| --- | --- | ---: | ---: | ---: | ---: |
| `sliced-size` | Focused | 4/4 | 2 | 3,683 / 298 | 43.01 |
| `sliced-size` | Official mini loop with typed tools | Ungraded | 4 | 10,833 / 1,621 | 36.87 |
| `chunked-exact` | Legacy context | 4/4 | 3 | 9,216 / 1,365 | 54.86 |
| `chunked-exact` | Focused | 4/4 | 4 | 6,856 / 863 | 50.04 |
| `chunked-exact` | Official mini loop with typed tools | Ungraded | 3 | 9,659 / 1,170 | 29.52 |

The cross-file focused cell preserved all four blind passes with 25.6% fewer input tokens. Packed context fell from 24,315 to 8,980 estimated units. The focused cell used one more provider request, with an invalid structured response recorded during its first call. The evaluated model had one realization per arm, so several source-selection and generation effects cannot be disentangled. In both live focused cells there were zero observed tool cache hits. A separate scripted workflow regression demonstrated a duplicate-read cache hit and no-op edit termination. Memory gating was checked offline. It was held off in all online cells, so there is no Phase 8 memory performance claim.

The mini loop loaded the official package and used the shared metered adapter in both cells. Both attempts recorded a structured response validation error and then encountered a per-run reservation denial, `run_token_limit`. Neither submitted a candidate to blind scoring. These are two observed failures of the measured typed integration at its budget. AgentForge counts baseline and independent tests as separate tool operations. In the comparator, a submit operation encapsulates its verification and both use the same external grader. Timing on a budget-stopped trial does not represent solution latency. No result generalizes to the stock framework.

The online study used **16 requests, 40,247 input and 5,317 output tokens**, for **45,564 total**, including the focused smoke. All 16 requests returned usage. There was no global budget stop and no configured price. The three passing candidates also passed `git apply --check` against the unchanged pinned checkout, with no approval or publication.

## Release verification and limits

- Actual browser evidence covers FastAPI, React, worker restart, durable checkpoint, approval, and artifact retrieval. The memory and benchmark displays use authenticated access or genuine previously recorded results as noted above. Docker validation and online inference were measured in WSL.
- Final Windows regression passed **223 tests** and skipped **5** in 192.23 seconds. WSL passed **16** container and symbolic-link checks, covering every Windows skip. The React production build passed. The final documentation and added regression test do not change the online experiment source.
- The paired study uses public Python repository maintenance tasks and a restricted external interface. Dynamic dependency discovery, vector-memory evaluation, arbitrary project tooling, official SWE-bench, and performance at larger scale are outside its verified scope.
- The private local bundle carries source history and release tags. The project does not ship a top-level license grant. The attached third-party license record describes dependencies only. No source was pushed or publicly posted.
