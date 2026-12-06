# AgentForge benchmark recovery

**Scope:** Local candidate `c412d442da476602b498746564e39d4b6681493d` based on `0fcf25e260f99bd563ecca7e9c21772ed9fc1eb8`. The source change is limited to official empty-patch scoring and its regression. The release remains local pending explicit team distribution authorization.

## Official grader recovery

The interrupted historical attempt wrote an 83-byte instance log ending at `Creating container for pytest-dev__pytest-7490...`. It did not log a started container, applied patch, or test output. Its outer timeout and daemon shutdown obscured the original container error. The recovered Ubuntu session could execute `/bin/true` and reported 15 GiB of memory, 4 GiB of swap, 16 CPUs, and 878 GiB free on its Linux filesystem. The restart cleared the old kernel event history, so an OOM or kernel stall during the old boot cannot be confirmed.

The cached official and public-runner Docker image IDs survived export from `vfs` and import to a separate native-Linux `overlay2` data directory. Import changed the local size display and removed the registry reference, so image identity was checked by content ID. A no-network container passed create, start, process exit, and removal. Docker Hub was unavailable from the WSL session. No image was rebuilt and the official test image retained its original content ID.

| Current independent control | Official exit | Completed | Resolved | Official classification |
|---|---:|---:|---:|---|
| Reference patch | 0 | 1/1 | 1/1 | Resolved |
| Empty string patch | 0 | 0/1 | 0/1 | `empty_patch_ids`, skipped before testing |

Both controls use SWE-bench 4.1.0, task `pytest-dev__pytest-7490`, and the frozen dataset revision `b0dde1093fe417d83b7184254edf8199c1f0dff5`. The reference retest scored in 11.10 seconds after the evaluation loop began. The official test log and answer-bearing files remain on the private scorer side. [Gold summary](recovery/controls-resume/gold-summary.json) · [Empty summary](recovery/controls-resume/empty-control-summary.json) · [Official evaluation guide](https://www.swebench.com/SWE-bench/guides/evaluation/)

The prior graded Flask prediction, prior inert-patch control, and prior school API comparison remain historical evidence. The inert patch ran tests, while this round's empty prediction was classified before any tests. [Historical audit](Release-Audit.md)

## Local model protocol diagnostic

The loopback path was ModelServe → llama.cpp with Jinja chat templates, server EOS and 160 output tokens per diagnostic request. Model and template SHA-256 values, request payloads, finish reason, tool schemas, raw replies and parsed verdicts are retained.

| Qwen2.5-0.5B-Instruct Q4_K_M | Result | Input / output tokens |
|---|---|---:|
| Strict plain JSON | Rejected a fenced response. Removing only the outer fence produced the original proposed edit and passed 4/4 checks. | 95 / 35 |
| JSON Schema | Valid exact edit, 4/4 independent checks. | 94 / 35 |
| Native tool calling | Correct tool and stop type. Wrong original anchor and invalid replacement semantics. | 251 / 57 |

| Qwen2.5-Coder-1.5B-Instruct Q4_K_M | Result | Input / output tokens |
|---|---|---:|
| Strict plain JSON | Rejected a fenced response. Fence removal yielded valid syntax with 1/4 functional checks. | 95 / 26 |
| JSON Schema | Valid syntax and anchor with 1/4 functional checks. | 94 / 26 |
| Native tool calling | No valid call before the 160-token limit. | 251 / 160 |

These are synthetic protocol checks. The school endpoint was not called this round because its authorization and quota were not confirmed. [Raw 0.5B probe](recovery/models/qwen-instruct-0.5b.json)

The larger coding model had weaker behavior on this exact diagnostic. Its GGUF matches the upstream SHA-256, and results are reported per model. [Raw 1.5B probe](recovery/models/qwen-coder-1.5b.json) · [Upstream weight pointer](https://huggingface.co/Qwen/Qwen2.5-Coder-1.5B-Instruct-GGUF/blob/main/qwen2.5-coder-1.5b-instruct-q4_k_m.gguf)

## Development protocol

- Task: the existing development member `pytest-dev__pytest-7490`, at `7f7a36478abe7dd1fa993b115d22606aa0e35e88`. The issue text and a copied single-commit public checkout provide all model-visible material.
- Arms: one request with a fixed retrieved excerpt, a bounded read/replace tool loop, and the existing AgentForge repository workflow. The repository scope is `src/_pytest`. All arms reuse exact-anchor edit validation and a fixed offline public runner. Official evaluation is a separate step.
- Envelope: 5 model requests, 30,000 total tokens, 24 tools and 210 seconds per arm. The one-shot protocol deliberately admits one request from that envelope. Each request reserves up to 512 output tokens in the 12,288-token context. The full harness retains its existing internal conservative admission rules.
- The public runner must pass before the first model request. Its non-root UID requires readable snapshot modes even when the parent Linux scratch directory is private. Earlier failed starts from Git ownership and unreadable mounts are setup failures.
- A candidate numerator requires an official attempt and a resolved receipt. An unsubmitted arm has no official test or patch-application outcome. The full 16-task holdout requires development success and a frozen experiment configuration.

The Qwen2.5-0.5B Q4_K_M comparison completed with zero submitted predictions. The pinned public suite passed 104 tests. Model traffic and workspace events were captured even when an arm did not emit a patch.

| 0.5B arm | Model calls | Input / output tokens | Total seconds | Tool executions observed | Outcome |
|---|---:|---:|---:|---:|---|
| One-shot | 1 | 6,344 / 98 | 3.557 | 0 | Additional JSON keys and a duplicate key. The parser rejected the edit shape. |
| Basic tools | 1 | 6,346 / 512 | 13.900 | 0 | Generation reached the output cap before producing a recognized action. |
| Full Harness | 0 | 0 / 0 | 9.257 | 3 | Public checks passed. The 6,500-unit focused planner cap rejected mandatory issue context before dispatch. |

The upstream evaluator received zero model candidates from this comparison. Its resolved and patch-application rates are unavailable. [Raw arm results](recovery/development-qwen-instruct-0.5b/results.json)

The separate tokenizer diagnostic changed only admission accounting by wiring llama.cpp token counts through the existing provider budget interface. It admitted two Harness planning requests using 15,014 input and 1,024 output tokens in 53.865 seconds. Both responses reached the 512-token cap and failed JSON decoding. The result isolates the byte fallback as the first obstacle and the bounded output protocol as the next obstacle. No patch was submitted. [Tokenizer diagnostic](recovery/development-qwen-instruct-0.5b-tokenizer/results.json)

| 1.5B arm | Model calls | Input / output tokens | Total seconds | Tool executions observed | Outcome |
|---|---:|---:|---:|---:|---|
| One-shot | 1 | 6,344 / 512 | 23.856 | 0 | Output cap reached without a complete edit. |
| Basic tools | 1 | 6,346 / 512 | 24.483 | 0 | Output cap reached without a complete action. |
| Full Harness | 0 | 0 / 0 | 8.506 | 3 | Mandatory issue context rejected before dispatch. |

The 1.5B Harness tokenizer diagnostic reached two planning requests, 15,014 input and 1,024 output tokens in 60.996 seconds. Both reached the output cap and were rejected as invalid JSON. Across both models the matched primary comparison exercised one of eight development tasks, emitted zero patches, and submitted zero predictions. The 16 frozen holdout tasks remain unopened for generation. [Raw 1.5B arms](recovery/development-qwen-coder-1.5b/results.json) · [1.5B tokenizer diagnostic](recovery/development-qwen-coder-1.5b-tokenizer/results.json)

For a subsequent development wave, preserve both tool failures and try the shorter frozen pytest development issue once its pinned snapshot and scoring image are available. Keep exact tokenization, use a smaller role-specific plan schema, and check response headroom before admitting a stage. Validate any protocol change on the development split before freezing holdout settings.

## Local candidate verification

The full Windows suite ran from the source checkout with its Git object store, with 323 passed and 10 skipped. Skips cover optional Docker suite entry points, separately installed components and Windows symbolic link privileges. The official Docker controls and the 104-case public runner were run separately. A fresh local clone reproduced the scoring CLI and SDK fixture. [Local full-suite JUnit](recovery/platform-regression.xml) · [Focused scorer JUnit](recovery/scoring-regression-short-path.xml) · [Fresh local clone transcript](recovery/fresh-local-clone-smoke.txt)

Automated approval review rejected the private per-instance report extraction due to potential leakage of hidden-test information. The deliverable relies on the official aggregate reports and preserves the raw scorer artifacts in the private Linux directory.

## Release and provenance

Original competition contributors appear in the Git history as 王俊宇, Jerry Wang, Jeremy Tan, and Tanlx473. These are recorded Git identities. The checked history has no top-level project license. Third-party license records identify dependency terms, and the underlying source distribution still requires the team's explicit permission. [Historical component license audit](Release-Audit.md) · [GitHub licensing guidance](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/licensing-a-repository)

The team fork and stable refs remain available as historical portfolio references. Independent GitHub creation, hosted Actions, remote clone and public candidate tagging await the required authorization. [Existing stable source](https://github.com/wjy-Jerry/2026CityUDGHackathon/tree/0f97434344a9eb3a5927f0adfcf9940395d0a88b)
