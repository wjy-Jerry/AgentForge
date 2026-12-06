# AgentForge model compatibility and development benchmark

Local candidate `9ee5bc8b7a7325ffe4f00dd297ce0f6e9dafcea1` extends `c412d442da476602b498746564e39d4b6681493d` with an experimental compact planning adapter and evidence reporting. The normal Harness and scorer remain the comparison controls.

## Where 512 came from

The earlier pilot set each outgoing request to 512, configured its experiment ledger to reserve a maximum of 512 output tokens, and used a ModelServe profile whose `max_output` was 512. Its Code role also set `CODE_MAX_OUTPUT_TOKENS=512`. The generic Code setting does not govern the Design role. The pilot relay and shared ledger applied their caps to the planning requests.

The original ModelServe profile returned HTTP 400 to a 1,024-token request. A separate local profile let the identical request reach llama.cpp. That profile allowed up to 4,096 tokens. The engine used the GGUF Jinja template, a 16,384-token context, and no client stop sequence. Holds on the aggregate token budget remain separate from the per-reply cap. The tokenizer count on rendered input matched the provider's `prompt_tokens` on every completed sweep call, and prompt plus completion equaled total. [Rejection receipt](compatibility/qwen-coder-1.5b/gateway-512-rejects-1024.json) · [Runtime and template](compatibility/qwen-coder-1.5b/runtime-provenance.json)

| Qwen2.5-Coder-1.5B Q4_K_M on RTX 4060 | Prompt tokens | Output tokens | Finish | Plan outcome |
|---|---:|---:|---|---|
| 512 | 7,219 | 512 | length | JSON parse failed |
| 1,024 | 7,219 | 305 | stop | Schema valid, two source paths absent from pinned tree |
| 2,048 | 7,219 | 305 | stop | Same schema result and absent paths |
| 4,096 | 7,219 | 305 | stop | Same schema result and absent paths |

`RepositoryPlan` validation was rerun on the captured output. Repeated calls reused prompt cache, so the sweep does not compare cold latency. The shorter protocol returned the two required string fields using ordinary JSON in 32 output tokens and JSON Schema in 34. The native tool variant reached the 512 cap without returning the expected call. These checks measure the response contract and leave task correctness to the runner. The formatter removes only a single outer JSON fence when present. [Schema and path validation](compatibility/qwen-coder-1.5b/strict-plan-validation.json) · [Native reply](compatibility/qwen-coder-1.5b/short-native.json)

## Blinded development execution

The independent service-log replay reproduced all four 1.5B finish reasons and token counts. Its timestamped llama.cpp and ModelServe logs are retained alongside the original raw request and response files. [Service-log replay](compatibility/qwen-coder-1.5b-service-log-replay/runtime-provenance.json)

The verified Qwen3-4B-Instruct-2507 Q4_K_M quantization ran on the same RTX 4060. Observed device memory moved from 25 MiB to 4,909 MiB after loading. The four identical-prompt caps all ended at `stop` and returned a structurally parseable plan. Observed outputs were 389, 386, 386, and 386 tokens on the same 7,219-token input. The short plain JSON and JSON Schema probes consumed 20 and 21 output tokens. Native tool calling returned the expected named tool and two typed arguments in 33 tokens with `finish_reason=tool_calls`. These probes validate contract mechanics. [4B weight and checksum](compatibility/qwen3-4b-weight.json) · [GPU load evidence](compatibility/qwen3-4b-q4/gpu-loaded.txt) · [4B native tool reply](compatibility/qwen3-4b-q4/short-native.json) · [Quantization publisher](https://huggingface.co/unsloth/Qwen3-4B-Instruct-2507-GGUF/blob/main/Qwen3-4B-Instruct-2507-Q4_K_M.gguf)

The primary arms share `pytest-dev__pytest-7490`, base `7f7a36478abe7dd1fa993b115d22606aa0e35e88`, 7-call and 45,000-token per-arm ceilings, a 2,048-token response cap, and the same pinned public test image and writable source scope. The original issue stays in the frozen manifest. A deterministic filter removes its long `pip list` details block for all three arms. The source loader provides Git objects from the pinned public snapshot. The scorer consumes only submitted diffs and stays separate from generation.

The one-shot protocol admits one call. The minimal loop borrows the action/observation structure of mini-SWE-agent, a constrained repository interface from SWE-agent, and event evidence from OpenHands. It reuses AgentForge's exact-anchor validator and public test runner. The matched comparison keeps the Harness's original planning schema. [mini-SWE-agent control flow](https://mini-swe-agent.com/latest/advanced/control_flow/) · [SWE-agent documentation](https://swe-agent.com/latest/) · [OpenHands SDK](https://docs.openhands.dev/sdk)

| 1.5B arm | Requests | Input / output tokens | Seconds | Outcome |
|---|---:|---:|---:|---|
| A · single patch | 1 | 1,570 / 967 | 6.244 | Original and replacement were identical |
| B · minimal loop | 7 | 11,721 / 2,254 | 42.170 | First response truncated, then repeated premature submit |
| C · full Harness | 2 | 7,746 / 4,096 | 38.008 | Both planning outputs truncated and failed JSON decoding |
| B · shorter staged follow-up | 7 | 17,196 / 354 | 3.669 | Search executed, but the model passed the search query where a file path was required |
| D · compact plan follow-up | 3 | 7,781 / 301 | 12.037 | Planning decoded, then repository scope rejected the proposed paths |

All five 1.5B trials preserved raw requests, responses, usage, and tool events. The 104-case public baseline passed. No 1.5B patch reached the official scorer. The D follow-up changed the planning transport schema and retained Harness scope validation. The failure moved from decoding to repository scope. [Primary 1.5B evidence](compatibility/qwen-coder-1.5b/development-summary.json) · [Compact plan result](compatibility/qwen-coder-1.5b/diagnostic/D-compact-plan/result.json)

### Qwen3-4B matched comparison

| Arm | Calls | Tool calls | Input / output tokens | Seconds | Patch apply | Public tests | Official resolved |
|---|---:|---:|---:|---:|---|---|---|
| A · single patch | 1 | 1 | 1,570 / 271 | 14.036 | 1/1 | Passed | 0/1 |
| B · minimal loop | 5 | 4 | 17,816 / 1,171 | 36.825 | 1/1 | Passed | 0/1 |
| C · full Harness | 2 | 3 | 6,244 / 1,050 | 37.290 | No submission | No candidate | No submission |

Both submitted diffs passed an independent `git apply --check` at the base commit and completed the official scorer. Both modified `src/_pytest/nodes.py`. The one-shot arm added a check for an attribute it assumed was present. The minimal arm added node-level xfail state. Passing the configured public assertion test file did not establish behavior for dynamically added xfail marks. The official receipts show zero resolutions. Both Harness replies were valid JSON and ended at `stop`. Revalidation located the same error in both replies at `steps[0].id`, which failed the 1–24-character identifier pattern. The Harness emitted no patch. No identifier, path or edit was corrected by hand. [Arm metrics](compatibility/qwen3-4b-q4/development-summary.json) · [A official receipt](compatibility/qwen3-4b-q4/development/A-one-shot/summary.json) · [B official receipt](compatibility/qwen3-4b-q4/development/B-minimal/summary.json)

The primary comparison covered one of eight frozen development tasks. With zero resolved submissions, the 16 holdout tasks stayed frozen. There are no new retrieval, context compression, or repair ablation measurements. The observations support investigating identifiers and requiring a focused public reproduction before comparing repair outcomes. They do not estimate an eight-task or full SWE-bench Lite score.

## Official score history and publication

This round reran both official SWE-bench 4.1.0 controls on `pytest-dev__pytest-7490`. The reference patch resolved 1/1. The empty patch received the official `empty_patch` classification with 0/1 resolved. These controls verify the grader. The previous recovery and Flask DeepSeek run remain distinct historical records. [Current official reference receipt](compatibility/official-controls/gold-summary.json) · [Current empty-patch receipt](compatibility/official-controls/empty-control-summary.json) · [Historical recovery](Benchmark-Recovery.md)

The school API remains gated on approved benchmark use, data handling policy and the remaining quota. Both models in this report ran locally. The team approved MIT distribution of the independent candidate and related history, with third-party terms retained. The existing competition fork and stable snapshots remain available as historical portfolio references. [Existing stable source](https://github.com/wjy-Jerry/2026CityUDGHackathon/tree/0f97434344a9eb3a5927f0adfcf9940395d0a88b)

The final local source suite passed 327 tests and skipped 10 optional or platform-specific tests. A fresh local clone reproduced the benchmark metrics and scorer entry points and the SDK Demo. [Full local test receipt](compatibility/platform-regression.xml) · [Fresh local clone](compatibility/fresh-local-clone.txt)
