# AgentForge portfolio handoff

Start with the [stable GitHub README](https://github.com/wjy-Jerry/2026CityUDGHackathon/blob/0f97434344a9eb3a5927f0adfcf9940395d0a88b/README.md) and its Quick Start. The [console screenshot](https://github.com/wjy-Jerry/2026CityUDGHackathon/blob/0f97434344a9eb3a5927f0adfcf9940395d0a88b/docs/release-assets/AgentForge-checkpoint-approval.png) shows an offline fixture waiting for approval after 3/3 independent checks. The [memory screenshot](https://github.com/wjy-Jerry/2026CityUDGHackathon/blob/0f97434344a9eb3a5927f0adfcf9940395d0a88b/docs/release-assets/AgentForge-memory-evidence.png) shows the recorded Memory comparison. The public stable snapshot is the sanitized V1.0 history and a README attribution commit. The [performance branch](https://github.com/wjy-Jerry/2026CityUDGHackathon/tree/feat/performance-optimization) contains the V1.1 experiments. Advanced Repair remains a local experiment.

## Architecture and demo

```mermaid
flowchart LR
    UI[React console or CLI] --> Queue[FastAPI and SQLite run queue]
    Queue --> Worker[Agent controller and LangGraph]
    Worker --> Source[Exact Git snapshot and source context]
    Worker --> Meter[Structured model adapter and budgets]
    Worker --> Patch[Scoped and versioned patch]
    Patch --> Docker[Offline Docker and test runner]
    Docker --> Worker
    Docker --> Gate[Independent verification and human approval]
    Gate --> Artifact[Verified patch or demo ZIP]
```

Run the API and worker from the stable README, then open the console at `http://127.0.0.1:8010/`. Select the records fixture and adaptive execution, enable the reproducible defect and approval options, and start the run. Show the failure and repair events, the independent verification result, the approval prompt, and the downloadable artifact after approval. This existing demo uses zero model requests. The separate repository workflow uses a pinned Python repository, operator write roots, and Docker. [Repository Quick Start and isolation](https://github.com/wjy-Jerry/2026CityUDGHackathon/blob/0f97434344a9eb3a5927f0adfcf9940395d0a88b/docs/phase5-repository-agent.md)

## Contributions and claims

- The original hackathon team built the Markdown-to-FastAPI application generator and the initial custom agent orchestration. The Fork retains that history and attribution. [Original team repository](https://github.com/Tanlx473/2026CityUDGHackathon)
- Jerry Wang maintained the subsequent AI-assisted iteration. The personal work includes Git snapshot provenance, patch and tool scoping, layered verification, approvals, bounded source context, and durable evaluation accounting.
- LangGraph and its SQLite package are third-party runtime dependencies. The OpenAI Python client provides the provider protocol. The optional comparator reuses the pinned mini-swe-agent loop through the project's typed model and environment adapters. [Dependency and contribution boundary](https://github.com/wjy-Jerry/2026CityUDGHackathon/blob/0f97434344a9eb3a5927f0adfcf9940395d0a88b/docs/phase8-components.md)

**English resume bullets**

- Extended a team hackathon project into AgentForge, a repository-level Python coding harness with pinned Git snapshots, scoped patches, offline Docker verification, and human approval through a FastAPI/React console.
- Built a shared model budget and paired evaluation pipeline. In one cross-file coding task, focused context reduced input from 6,515 to 4,147 tokens while both variants passed 4/4 blind checks and used two requests.

**中文简历表述**

- 在团队黑客松项目基础上，个人结合 AI 辅助开发迭代 AgentForge，构建基于固定 Git 快照的 Python 仓库修复流程，支持补丁写入范围控制、Docker 离线验证和 FastAPI/React 审批。
- 构建共享模型预算账本与配对评测。在一道跨文件任务中，聚焦上下文将输入从 6,515 降到 4,147 Token，两组均使用 2 次请求并通过 4/4 独立盲测。

The context result applies to `chunked-exact`. The `packaging` pair did not reproduce that gain and the focused candidate exited at patch validation. The one official SWE-bench Lite prediction from V1.1 completed grading with 0/1 resolved. The Advanced Repair gold reference controls verify the grader environment. [V1.1 raw denominators and limitations](https://github.com/wjy-Jerry/2026CityUDGHackathon/blob/3cfd175198539bb117c0a24d559bfac237743d43/docs/v11-performance.md) · [Advanced Repair offline results](advanced-repair.md)

## Closeout decisions

- The Advanced Repair follow-up refreshes the affected source window for a bounded same-step retry. Typed syntax rejection carries the proposed line without echoing generated code. Exact patch application and independent verification remain in force.
- Focused context keeps ranked modules in retrieval order and updates excerpt ranges when trimming. Offline assertions cover ranking, trimmed provenance, a missing exact anchor, and invalid Python with a completed predecessor step. Historical `patch_ValueError` events do not identify which subtype occurred across real tasks. The regression evidence covers controller behavior on fixtures. Model generalization remains open.
- The reported V1.0 and V1.1 measurements retain their original run and code provenance. Keep V1.0 as the stable recommendation. A new release candidate needs matched real-model quality and budget evidence on independent repositories.
- The closeout regression recorded 272 Windows passes with six platform or Docker opt-in skips and 58 WSL passes with Docker enabled. A zero-model rerun of the four development localization tasks reproduced the prior Recall@3 and MRR@3. No provider requests were made during closeout.
