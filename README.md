# AgentForge

The local deep-harness branch documents its repository execution, runtime selection,
checkpoint recovery and SWE-bench evidence in [Architecture and verification](docs/deep-harness.md).

AgentForge is a Python coding agent and execution harness for producing reviewable repository patches from issue descriptions and pinned Git revisions. It records what the model read and attempted, checks changes against explicit write boundaries, and tests candidates in a separate execution environment.

**Status.** Engineering release candidate under MIT. The model comparison covers one frozen development task. Two generated patches reached the official SWE-bench 4.1.0 scorer and neither resolved the task.

## Architecture

```mermaid
flowchart LR
    Entry["CLI · Repository SDK · API"] --> Run["Repository workflow"]
    Run --> Source["Pinned Git snapshot"]
    Run --> Context["AST · FTS5 · RetrievalForge"]
    Context --> Source
    Run --> Model["Metered model gateway"]
    Run --> Patch["Exact anchored edits"]
    Patch --> Docker["Isolated Docker verifier"]
    Run --> Store["SQLite checkpoints and events"]
    Run --> Approve["Approval and artifact delivery"]
    Docker --> Approve
    Prediction["Candidate diff"] --> Score["Independent SWE-bench scorer"]
    Score --> Receipt["Official resolved receipt"]
```

## Repository execution

```mermaid
flowchart TD
    A["Pin source and load issue"] --> B["Retrieve context and plan"]
    B --> C["Validate plan and apply edits in candidate"]
    C --> D["Run public tests"]
    D --> E{"Independent verification"}
    E -->|"Passed"| F["Approval or delivery"]
    E -->|"Failed, budget available"| G["Attach bounded diagnostics"]
    G --> B
    E -->|"Failed, budget exhausted"| H["Persist failed result and artifacts"]
```

## Quick start

Clone the repository and use Python 3.12.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install .
agentforge-sdk --state ./demo-state 7 13 -2
```

The arithmetic fixture should return 18 with one tool call and zero provider requests. The captured [terminal transcript](docs/flagship/terminal-demo.json) uses the actual SDK and fixture transport.

For repository execution and automated tests:

```bash
python -m pip install -r requirements.txt -r requirements-mcp.txt -r requirements-telemetry.txt
python -m pip check
python -m harness.repository_cli --help
docker build -f infra/runner.Dockerfile -t agent-harness-runner:local .
python -m harness.doctor --require-docker
python -m pytest -q
```

Use `harness/repository_sdk.py` for repository embedding and `harness/sdk.py` for custom tools and checkpointed model loops. Start with version-bound source paths and explicit tool capabilities. [Comparative engineering notes](docs/flagship/Comparative-Research.md)

## Independent benchmark scoring

The Lite manifest freezes eight development and sixteen holdout instances at a specific data revision. The [checked-in manifest](docs/flagship/SWE-Lite-Blinded-Manifest.json) lists the task IDs and input hashes. Generate the exact manifest with issue text from the pinned Arrow file. Generation consumes that manifest and the corresponding Git snapshot. Keep the Arrow data, official patches, tests, and raw scorer artifacts in an operator-owned scoring directory.

```bash
python -m pip install 'swebench==4.1.0'
python -m evaluation.swe_lite_manifest select --arrow /private/swe-bench_lite-test.arrow \
  --revision b0dde1093fe417d83b7184254edf8199c1f0dff5 --output /public/SWE-Lite-Blinded-Manifest.json
python -m evaluation.swe_lite_score --arrow /private/swe-bench_lite-test.arrow \
  --manifest /public/SWE-Lite-Blinded-Manifest.json --ids pytest-dev__pytest-7490 \
  --gold --output /private/gold-7490
```

For candidate scoring, supply `--predictions ARM.jsonl` and a new scoring output directory. The adapter verifies the Arrow SHA-256, recalculates the original public selection, pins the official harness package, and preserves the official resolution rule. Historical infrastructure controls and model diagnostics are documented in the [evaluation record](docs/flagship/Release-Audit.md).

The recovery adds `--empty-control` for the official empty-patch classification. The reference control resolved 1/1 and the empty control resolved 0/1 on the same development instance. Use the Git clone for the full repository test suite because several tests read pinned commit objects. [Current recovery report](docs/flagship/Benchmark-Recovery.md)

The compatibility report records a four-cap replay, the actual input and output usage, same-task A/B/C comparisons and the compact planning diagnostic. [Model compatibility and benchmark evidence](docs/flagship/Model-Compatibility.md)

The [real-task pilot protocol](docs/real-task-pilot.md) adds a separately pinned Verified holdout, shared scoring for both datasets, and an upstream mini-SWE-agent comparison runner.

## Scope and contributors

The original hackathon team developed the application generator and initial agent orchestration. Later AgentForge work added repository-focused execution, context management, verification, and evaluation infrastructure with AI assistance. The original Git history identifies the contributors. [Team source](https://github.com/Tanlx473/2026CityUDGHackathon)

Coverage is strongest for bounded Python maintenance. Public tests and fixtures cover only the behaviors they assert. Repository index quality, tool reliability, and final patch quality depend on the task and the model. Long-term memory remains opt-in. Report official evaluation by dataset revision, fixed task list, model, arm, and attempt policy.

[MIT license](LICENSE) · [Contributors](CONTRIBUTORS.md) · [Third-party notices](THIRD-PARTY-NOTICES.md) · [Git history mapping](docs/flagship/history-map.txt) · [Career brief](docs/flagship/Career-Brief.md) · [Source reading and interview guide](docs/flagship/Interview-100.md)
