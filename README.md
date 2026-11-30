# AgentForge

AgentForge is a repository-level coding harness with explicit model and tool budgets, isolated verification, and human approval. It grew out of a City University of Hong Kong (Dongguan) hackathon project that generated FastAPI applications from Markdown specifications. Both the application-generation workflow and the pinned-repository workflow remain available.

The release candidate preserves the original linear implementation, a fixed LangGraph pipeline, and adaptive execution. Repository runs use a focused Python/AST map, bounded file excerpts, exact versioned edits, and independent acceptance. Optional cross-task memory starts disabled. Use the bundled phase reports for measured results and known limits.

## Quick start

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
    Context --> Graph[Linear or LangGraph execution]
    Graph --> Meter[Metered model gateway]
    Graph --> Candidate[Restricted versioned edits]
    Candidate --> Docker[Offline Docker and test runner]
    Docker --> Graph
    Graph --> Gate[Independent acceptance and approval]
    Gate --> Output[Diff or application ZIP]
    Graph <-. optional .-> Memory[Scoped experience store]
    API --> Trace[Run events and evaluation exports]
```

The controller reads committed Git objects and builds a separate candidate workspace. Model responses go through structured schemas and allowlisted tools. Candidate tests execute in an offline Docker container. Independent scoring and human approval sit before final delivery. The primary repository runtime uses the existing metered provider adapter, Git provenance, and a scoped memory store. It does not install an external agent into the production worker.

## Measurement and release evidence

- [Final release report and reproducibility](docs/phase8-release.md)
- [Verified project facts](docs/verified-project-facts.md)
- [Open-source integration, probes, and licenses](docs/phase8-components.md)
- [Paired evaluation and ablations](docs/phase6-evaluation.md)
- [Memory experiments and replay controls](docs/phase7-memory.md)
- [Earlier generation, repair, and execution audit](docs/phase3-audit.md)

All provider-facing final-stage attempts share a single durable budget ledger. The external comparator uses a pinned upstream mini-swe-agent loop with our restricted operations instead of its standard shell interface. Comparisons are custom tasks under a common independent grader. They are not official SWE-bench scores.

## Scope

The repository importer targets bounded text repositories with Python tests and dependencies already present in the runner image. Symbol indexing uses Python AST and static imports. Dynamic imports, arbitrary dependency installation, hostile multi-tenancy, and arbitrary shell actions are outside the supported scope. Container isolation and human approval remain required for final delivery.

The preceding Chinese development README remains available through `git show phase7-rc1:README.md`.
