# Final validation candidate

Use Python 3.12. The candidate includes the original team's application generator and initial orchestration. Later harness and evaluation work used AI assistance. The preserved contributor history is the attribution record. The team repository has no project-level license on record. Obtain the applicable contributor authorization and distribution terms before releasing an independent distribution. The candidate package is prepared for local review.

## Independent SDK Quick Start

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install .
agentforge-sdk --state ./demo-state 7 13 -2
```

The SDK demo returns 18 with its built-in offline transport. For the repository controller, use the same Python version and install the listed packages in an isolated environment.

```bash
python -m pip install -r requirements.txt -r requirements-mcp.txt -r requirements-telemetry.txt
python -m pip check
docker build -f infra/runner.Dockerfile -t agent-harness-runner:local .
python -m pytest -q tests/test_native_sdk.py tests/test_effectiveness_runner.py tests/test_industry_trace.py
```

## Trace path and MCP demo

```mermaid
flowchart LR
    Runtime[Agent Runtime] --> Gateway[Metered Model Gateway]
    Runtime --> Tool[Allowlisted MCP client]
    Tool --> Bridge[RetrievalForge stdio bridge]
    Bridge --> HTTP[Snapshot-bound RetrievalForge HTTP]
    Runtime --> Verification[Offline Docker Verifier]
    Gateway --> Jaeger[Local OTLP and Jaeger]
    HTTP --> Jaeger
    Verification --> Jaeger
```

Start Jaeger using the companion RetrievalForge Compose file. Configure `HARNESS_OTLP_TRACES_ENDPOINT=http://127.0.0.1:4318/v1/traces` and the equivalent RetrievalForge variable in the processes that opt into tracing. Use the bridge interpreter configured for MCP 2.3.0. The bridge needs a bound snapshot and its complete repository or package scope. Example arguments and the independent stdio interoperability command are in [the integration guide](industry-extension.md).

The cross-component validation invokes a scripted local model transport, the actual model gateway, MCP stdio, RetrievalForge's live HTTP symbol endpoint and an offline Docker pytest container. It checks parent links, timeout and cancellation cleanup, and replay digest rejection. Prompts, raw tool payloads and sandbox stdout are excluded from diagnostic spans.

## Gated SWE-bench Lite follow-up

```bash
python -m evaluation.effectiveness_runner "$BLINDED" wave.json \
  --arm A B D F-skills G-no-repair --ids pytest-dev__pytest-7490 --tier tight
```

This preflight freezes five arms with equal per-arm budgets. A/B compares scheduling, B/D compares retrieval, D/F-skills compares Skills, and D/G-no-repair compares Repair. The total envelope is 25 calls and 90,000 tokens. Use only operator-approved public profiles and explicit API authorization, then execute the command with a new run directory in place of `wave.json`, `--profiles "$PUBLIC_PROFILES"` and `--execute-authorized`. Run the official Docker grader independently with hidden resources kept outside the generation workspace. See [the evaluation guide](effectiveness-delivery.md) for recovery semantics and metric availability.

## Release notes

- Fixed the live CLI argument mismatch before provider validation and dispatch.
- Marked returned verifier timeout and failed verdicts as sanitized trace errors.
- Verified the scripted control and independent installation locally. Real provider effectiveness and hosted CI require separate evidence.
