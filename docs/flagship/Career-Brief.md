# AgentForge 求职材料

## 项目一句话

**中文**：面向真实代码仓库的 Coding Agent 和执行框架，将版本绑定的代码检索、受控补丁、Docker 独立验证、断点恢复与可复盘评测串成一条工作流。

**English** — A repository-level coding agent and execution harness that combines revision-bound code retrieval, constrained patching, independent Docker verification, recoverable state and reproducible evaluation.

## 各岗位双语描述

| 方向 | 中文 | English |
|---|---|---|
| AI Coding Agent | 构建从 Git 基准提交到候选补丁的仓库级工作流，融合 AST 与 FTS5 定位，按写入范围应用精确编辑，并用独立断言驱动修复。 | Built a repository-level issue-to-patch workflow with AST and FTS5 localization, write-scoped exact edits, and bounded repair driven by independent checks. |
| AI Agent 研发 | 实现规划、类型化工具调用、反馈重规划、审批与恢复，并用故障注入验证控制器行为。 | Implemented planning, typed tool execution, feedback-driven replanning, review and recovery, and validated controller behavior with fault injection. |
| Agent Harness | 将模型调用与工作流控制分离，为执行步骤提供 SQLite 状态、预算预留、事件追踪和独立验收。 | Separated model dispatch from orchestration and added SQLite checkpoints, pre-dispatch budget reservations, event traces, and independent acceptance checks. |
| Context Engineering | 基于固定提交组合符号、依赖边、显式路径与错误帧，按输入和输出额度装配上下文。 | Assembled context from commit-scoped symbols, dependency edges, explicit paths, and error frames under input and output token limits. |
| Agent Infrastructure | 将容器执行、审批、MCP 调用、模型网关与事件记录接入统一任务工作流，覆盖取消、超时和恢复。 | Integrated container execution, approvals, MCP, a metered model gateway, and event recording into a task workflow with cancellation, timeouts, and recovery. |
| Agent Evaluation | 对接 SWE-bench Lite 官方独立评分，冻结 24 项清单和数据哈希，用固定分母报告预测提交、应用和解决情况。 | Integrated independent SWE-bench Lite scoring, froze 24 task identities and the dataset digest, and defined fixed-denominator reporting of submission, application, and resolution. |
| AI 全栈与后端 | 为仓库任务提供 Python SDK、CLI 和 FastAPI 服务，结合 SQLite 保存任务状态，并在 React 界面展示任务进展与审批。 | Exposed repository tasks through a Python SDK, CLI, and FastAPI service, persisted task state in SQLite, and surfaced execution progress and approvals in React. |

## 四条量化说明

1. **上下文对照**：历史 `chunked-exact` 配对中，输入从 6,515 降至 4,147 token（约 36.3%）；两组各 2 次调用并通过 4/4 独立测试。另一个 `packaging` 案例未复现收益。
2. **定位对照**：历史 4 项开发任务中，融合排序的 Recall@3 为 0.917、MRR@3 为 1.000，查询中位数 24.47 ms；结构 AST 为 0.917、0.875、8.16 ms。定位指标不等价于任务解决率。
3. **官方评测**：历史 Flask 单次真实模型预测的补丁成功应用，通过 1/2 项变更测试和 50/50 项回归测试，官方判定 0/1 resolved；对照参考补丁通过 2/2 和 50/50。单次诊断应带任务 ID 和模型条件。
4. **官方评测恢复**：用同一 SWE-bench 4.1.0 镜像内容 ID 在 WSL `overlay2` 独立复验。参考补丁 1/1 resolved，空补丁 0/1，被上游分类为 empty patch。该结果验证评测链路。

本轮协议复验中，Qwen2.5-0.5B 的 JSON Schema 输出通过 4/4 合成断言，普通 JSON 回复去除外围围栏后通过 4/4，原生 tool call 的参数被拒。历史模型测试与本轮官方控制分别记录。[本轮复验](Benchmark-Recovery.md)

在一项冻结开发任务中比对 Qwen2.5-0.5B 和 Qwen2.5-Coder-1.5B 的单次生成、工具循环与完整 Harness。两款模型均无可提交补丁。精确 tokenizer 将 Harness 从规划前拦截推进到实际请求，随后两款模型都因输出截断而未生成可解析计划。留出集未启动。

**本轮可写进简历的兼容性实测**：在 RTX 4060 上，对同一 7,219-token 规划输入复验 512、1,024、2,048、4,096 四档输出上限。512 档截断。其余三档生成 305 个输出 token，均通过规划 Schema 校验，但包含两个不存在的仓库路径。另用同任务的三组对照定位了截断、无效编辑和过早提交。

**English** — Measured four output ceilings against the same 7,219-token planning input on an RTX 4060. The 512-token cap truncated the 1.5B response. The other three caps produced a 305-token schema-valid plan whose proposed repository paths failed scope validation. [Model compatibility results](Model-Compatibility.md)

**可量化的开发题结果**：在一个冻结的 SWE-bench Lite 开发任务上，以相同的 Qwen3-4B 模型和总预算对照三种执行方式。单次基线、最小 Agent 的补丁均可应用，各获 0/1 官方 resolved。完整 Harness 两次因规划标识不合法早停，无提交。

**English** — Compared three execution modes using the same Qwen3-4B model and token envelope on one frozen SWE-bench Lite development task. The one-shot and minimal loop each emitted an applicable patch and scored 0/1 resolved. The full Harness stopped after two plan identifier validation failures and emitted no patch. [Official development receipts](Model-Compatibility.md)

## 技术权衡

AgentForge 自研部分包括仓库任务编排、版本绑定的精确编辑约束、审批和回放证据。LangGraph 提供可选的工作流与检查点机制，Docker 承载隔离，SWE-bench 提供官方容器测试及判定，ModelServe 与 llama.cpp 承载本地模型服务。可把这些组件对应到源码阅读路线，避免把上游能力写成自研成果。

- **补丁约束**：精确锚点提高版本可复核性，但模型生成格式和锚点错配会导致早停。诊断记录路径、阶段与拒绝码来区分模型错误和边界拒绝。
- **检索与压缩**：AST/FTS5 和版本绑定减少无关上下文，代价是索引成本、动态依赖漏召回以及多轮检索开销。使用匹配的预算和输出指标判断收益。
- **断点恢复**：SQLite 事务能保存状态与事件，但外部副作用需要专门的幂等语义。区分候选补丁作业重放、记账结算和发布审批。
- **独立评分**：公开测试可供模型迭代，官方测试与参考补丁保留在评分侧。判定从官方回执读取，保留没有提交的实例作为分母。

## 链接与阅读路线

- 本轮基线 SHA：`74e46404f117d5f2148ac8f9e72180b3cf2bb60f`，为本地历史候选。
- 本轮本地候选：`9ee5bc8b7a7325ffe4f00dd297ce0f6e9dafcea1`。官方空补丁控制的候选基线是 `c412d442da476602b498746564e39d4b6681493d`。
- 已有 GitHub 稳定展示：`0f97434344a9eb3a5927f0adfcf9940395d0a88b`。[稳定快照](https://github.com/wjy-Jerry/2026CityUDGHackathon/tree/0f97434344a9eb3a5927f0adfcf9940395d0a88b)
- 已有性能实验：`3cfd175198539bb117c0a24d559bfac237743d43`。[公开性能快照](https://github.com/wjy-Jerry/2026CityUDGHackathon/tree/3cfd175198539bb117c0a24d559bfac237743d43)
- 团队已授权按 MIT 发布独立工程候选版。源码路线和 100 道面试题见 [Interview-100](Interview-100.md)。
