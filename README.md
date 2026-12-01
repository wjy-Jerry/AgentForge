# AgentForge

AgentForge is a repository-level coding harness with explicit model and tool budgets, isolated verification, and human approval. It grew out of a City University of Hong Kong (Dongguan) hackathon project that generated FastAPI applications from Markdown specifications. Both the application-generation workflow and the pinned-repository workflow remain available.

The release candidate preserves the original linear implementation, a fixed LangGraph pipeline, and adaptive execution. Repository runs use a focused Python/AST map, bounded file excerpts, exact versioned edits, and independent acceptance. Optional cross-task memory starts disabled. Use the bundled phase reports for measured results and known limits.

The local advanced queue also documents the optional RetrievalForge binding, offline comparison and blinded SWE-bench controls. [Advanced experiment guide](docs/advanced-queue.md)

The V2 experiment branch adds a repository scheduler selectable per profile and a standalone SDK. Try the arithmetic fixture without installing LangGraph or any application dependencies. [Native runtime and SDK guide](docs/native-runtime.md)

```sh
python -S -m harness.sdk_cli --state /tmp/agentforge-sdk-demo 7 13 -2
```

## Quick start

The effectiveness candidate adds a blinded, budgeted evaluation runner and opt-in operational controls. [Release candidate guide](docs/effectiveness-delivery.md) · [简体中文](README.zh-CN.md)

See the [industry extension developer guide](docs/industry-extension.md) for the optional SDK tool protocol, Skills and MCP integration.

Use Python 3.12 or 3.13, Node.js with npm, and Git. A Docker daemon is required for real repository execution. The offline application fixture works without a model API key.

```sh
python -m venv .venv
# Activate .venv for your shell, then run
python -m pip install -r requirements.txt
npm --prefix web ci
npm --prefix web run build
python -m uvicorn harness.api:app --host 127.0.0.1 --port 8010
```

In a second terminal with the same environment, start the worker.

```sh
python -m harness.worker
```

Open `http://127.0.0.1:8010/`. The offline records demo can inject a reproducible defect. Select the adaptive engine and require repair approval to see the run pause with validation evidence. Approve it in the console to resume and enable artifact download. UI controls are currently in Chinese.

For repository tasks, build the pinned local runner and check the environment.

```sh
docker build -f infra/runner.Dockerfile -t agent-harness-runner:local .
python -m harness.doctor --require-docker
```

Configure `OPENAI_API_KEY`, `OPENAI_BASE_URL` when using a compatible gateway, and `DESIGN_MODEL`, `CODE_MODEL`, and `TEST_MODEL` in a local ignored `.env` or environment. Set `HARNESS_REPOSITORY_PROFILES` to an operator-controlled JSON file describing an allowlisted local repository, exact commit, editable roots, and separate independent tests. Set `HARNESS_REPOSITORY_API_TOKEN` on the local API process and supply it through the console. Both processes use the same `HARNESS_ROOT`. See the [profile and verification guide](docs/phase5-repository-agent.md).

## Architecture

```mermaid
flowchart LR
    UI[React or CLI] --> API[FastAPI and SQLite run queue]
    API --> Worker[Controller and worker]
    Worker --> Context[Git snapshot and scoped Python map]
    Context --> Graph[Shared native or LangGraph workflow]
    Graph --> Meter[Metered model gateway]
    Graph --> Candidate[Restricted versioned edits]
    Candidate --> Docker[Offline Docker and test runner]
    Docker --> Graph
    Graph --> Gate[Independent acceptance and approval]
    Gate --> Output[Diff or application ZIP]
    Graph -.->|optional| Memory[Scoped experience store]
    API --> Trace[Run events and evaluation exports]
```

The controller reads committed Git objects and builds a separate candidate workspace. Model responses go through structured schemas and allowlisted tools. Candidate tests execute in an offline Docker container. Independent scoring and human approval sit before final delivery. The primary repository runtime uses the existing metered provider adapter, Git provenance, and a scoped memory store. It does not install an external agent into the production worker.

## Measurement and release evidence

- [Portfolio entry point, demo, and verified resume claims](docs/portfolio.md)
- [Advanced repair engine and offline evidence](docs/advanced-repair.md)
- [Performance and reliability study](docs/v11-performance.md)
- [Final release report and reproducibility](docs/phase8-release.md)
- [Verified project facts](docs/verified-project-facts.md)
- [Open-source integration, probes, and licenses](docs/phase8-components.md)
- [Final candidate setup, AgentOps, and release notes](docs/final-validation.md)
- [Paired evaluation and ablations](docs/phase6-evaluation.md)
- [Memory experiments and replay controls](docs/phase7-memory.md)
- [Earlier generation, repair, and execution audit](docs/phase3-audit.md)

The performance study shares one provider ledger across native, external, follow-up, and official-task inference. The mini-swe-agent comparator runs the pinned upstream loop through the project's typed tools and independent grader. The study reports those custom tasks separately from the official SWE-bench Lite trial and the offline regressions. `v1.0.0-rc1` remains the recommended stable release.

Memory remains off by default. An operator-configured profile can opt into `--memory-policy on` or `--memory-policy auto` in `harness.repository_cli`. Auto considers verified procedures on the first plan, fits them after repository evidence, and uses current verification feedback during repair. The API accepts the corresponding `memory_policy` field.

## Scope

The repository importer targets bounded text repositories with Python tests and dependencies already present in the runner image. Symbol indexing uses Python AST and static imports. Dynamic imports, arbitrary dependency installation, hostile multi-tenancy, and arbitrary shell actions are outside the supported scope. Container isolation and human approval remain required for final delivery.

The preceding Chinese development README remains available through `git show phase7-rc1:README.md`.
