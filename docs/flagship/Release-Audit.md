# AgentForge 发布审计与评测记录

**本轮基线**是 `74e46404f117d5f2148ac8f9e72180b3cf2bb60f`（`agentforge/final-targeted-freeze`）。该快照包含较新的 native runtime、仓库修复、预算和拒绝原因追踪。评分适配器、回归与 ModelServe 诊断脚本提交于本地 `0fcf25e260f99bd563ecca7e9c21772ed9fc1eb8`。公开展示引用此前已核实的稳定和性能快照。

| 版本 | 核对结果 |
|---|---|
| 比赛 fork 主分支 | 远程 `b07b9350319807d3ad0f45df2e7305e4775620f1`，保留最初的 Markdown-to-FastAPI 竞赛应用。 |
| 公开稳定快照 | `0f97434344a9eb3a5927f0adfcf9940395d0a88b`，包含 v1 集成与归因说明。 |
| 公开性能分支 | `3cfd175198539bb117c0a24d559bfac237743d43`，包含 v1.1 配对结果和 Flask 单次诊断。 |
| 后续开发候选 | 比对 `feat/advanced-repair-engine`、高级队列、Native v2、行业集成、真实评测和最终冻结的提交。选 `74e4640` 继续本地开发。 |

## 实现与测试覆盖

| 范围 | 证据入口 | 边界 |
|---|---|---|
| Runtime、任务 DAG、多轮工具 | `harness/sdk.py`、`runtime.py`、`dag.py`、`dag_journal.py`、`workflow_backend.py`；Native SDK/DAG 和并行回归 | SQLite 与工具外部副作用之间仍要依赖幂等语义。实例级并发回归与分布式吞吐是不同指标。 |
| 规划、执行、验证和修复 | `repository_workflow.py`、`repository_patch.py`、`repository_reproduction.py`；跨文件、原子 edits、错误基线和替代候选回归 | 模型计划与锚点出错会在候选生成前阻断。历史五臂在这两处失败。 |
| 上下文、检索、依赖 | `repository_context.py`、`repository_localization.py`、`structural_context.py`、`context_budget.py` | 结构支持以 Python 为主。静态关系不保证覆盖动态依赖。 |
| 记忆与 Skills | `experience.py`、`experience_policy.py`、`memory_langgraph.py`、`skills.py` | Memory 需要任务协议允许并保持 namespace/commit 隔离。历史结果方向不一致。 |
| 工具治理、沙箱、审批 | `repository_profiles.py`、`repository_sandbox.py`、`mcp_registry.py`、`mcp_tools.py`、`acceptance.py` | 本地 mock 与纯离线断言适合验证机制。实际容器需要单独的通过证据。 |
| Token 用量与恢复 | `model_gateway.py`、`provider_routes.py`、`runtime_store.py`、`evaluation/phase6_budget.py` | 供应商回报、估算、保守预留和未知用量分别记录。 |
| 日志与链路追踪 | `tracing.py`、`trace_replay.py`、`evaluation/effectiveness_runner.py` | 持久化拒绝码可追到失败阶段。历史真实对照缺失被拒原始输出，无法复盘确切文本。 |

抽查现有《Agent Harness 与 AI 基础设施实习生》简历。其 typed API、双后端、DAG、SQLite、审批和 Docker 验收描述都能定位到实现。简历上的 99 项、6 项和 27 项属于旧实验的不同测试口径，不能相加或直接换成本轮数字。模拟模型链路、真实供应商调用和官方评分分别标识。

本轮 Windows 定向回归 **105 通过、4 跳过**，覆盖仓库工作流、并发 DAG、重试与恢复、预算、上下文、沙箱策略和检索客户端。跳过项涉及两项 Docker、外部 MCP 配置及 Windows 符号链接权限。追加配置 RetrievalForge 后，独立的真实 stdio 互操作测试 **1 通过**，后端 HTTP 数据为测试 fixture。评分适配器 **4 通过**。从全新解压目录验证了两个 CLI 的帮助入口与 SDK 算术示例，示例输出 18。[核心回归](core-regression.xml) · [MCP 测试记录](retrievalforge-mcp.xml) · [实际终端输出](terminal-demo.json)

## 当前 SWE-bench Lite 运行

- 固定 `SWE-bench/SWE-bench_Lite` 的 test split、Hugging Face revision `b0dde1093fe417d83b7184254edf8199c1f0dff5` 和完整 Arrow SHA-256。清单含 8 个开发任务、16 个留出任务，覆盖 Django、pytest、SymPy、Sphinx。[冻结清单](SWE-Lite-Blinded-Manifest.json)
- 新增评分适配器按 Arrow SHA-256 和公开任务选择双重校验，使用本地固定子集调用 `swebench==4.1.0`。预测校验拒绝未知 ID、重复 ID、混合组和非法补丁。官方 resolver 及测试映射由上游 harness 执行。[评分适配器测试](scoring-adapter.xml) · [官方协议](https://www.swebench.com/SWE-bench/guides/evaluation/)
- 使用先前缓存的官方 pytest 镜像在 WSL Docker 28.5.2 启动 `pytest-dev__pytest-7490` gold control。本轮未获得 resolved 回执。Docker 日志记录容器创建路径与之后的终止信号，WSL 后续查询未返回。留出集成绩未测。
- 使用独立的合成函数检验免费本地 ModelServe 上的模型能力与输出格式。Qwen2.5-0.5B-Instruct Q4_K_M 共 2 次调用，174 输入 / 44 输出 token，严格格式通过 0/2。事后从首个回复的完整函数提取单一 return 表达式，通过 4/4 断言。第二个回复去掉 Markdown 围栏后通过格式检查，内容没有改变，断言 3/4。该实验无 SWE-bench 分母。[请求与原始响应](modelserve-probe.json) · [事后独立断言](evidence/modelserve-protocol-postmortem.json)

## 历史原始记录核对

| 实验 | 模型或对照 | 成绩与限制 |
|---|---|---|
| `pytest-dev__pytest-7490` | 官方参考补丁 | 完成 1/1，resolved 1/1，历史环境正向控制。 |
| `pytest-dev__pytest-7490` | 无功能变化的文档补丁 | 完成 1/1，resolved 0/1，历史环境负向控制。 |
| `pallets__flask-4045` | 历史学校 API `CS/DeepSeek-V4-Flash-FP8` 单次补丁 | 1/1 补丁应用，F2P 1/2，P2P 50/50，官方 resolved 0/1。 |
| `pallets__flask-4045` | 官方参考补丁 | F2P 2/2，P2P 50/50，resolved 1/1。 |
| `pytest-dev__pytest-7490` | 历史学校 API `CS/DeepSeek-V4-Flash-FP8` A/B/D/F-skills/G-no-repair | 5 个首尝试共 10 次请求、64,144 输入 / 2,267 输出 token。A/B 计划范围被拒，D/F/G 有补丁拒绝，0 个可评分输出。官方评分无完成样本。 |

原始汇总与历史运行数据保持历史实验标识，和本轮的本地诊断不合并。所有测量均为单例或小子集，不具备全量排行榜含义。[pytest 历史控制](evidence/historical-pytest-controls.json) · [Flask 历史评分回执](evidence/historical-flask-official-report.json) · [历史五臂用量与失败记录](evidence/historical-five-arm-runs.jsonl) · [历史公开评分记录](https://github.com/wjy-Jerry/2026CityUDGHackathon/blob/3cfd175198539bb117c0a24d559bfac237743d43/docs/v11-performance.md)

## 对照能力与集成结论

- 现有历史矩阵覆盖调度后端、检索来源、Skills 和关闭 repair 的路径。单次生成、基础工具 loop 与完整 harness 的同模型全矩阵尚缺共同计分证据。上下文压缩与长期记忆只引用历史小样本。正式结果应同时保存冻结分母、已评分分母、补丁应用、F2P/P2P、修复轮次、工具次数、输入/输出 token、耗时和失败类别。
- **RetrievalForge** 有版本绑定检索、MCP bridge、历史真实 HTTP 及追踪证据。当前记录不意味着每种评测任务都建立了索引。
- **ModelServe** 本轮实测本地模型请求与 usage。合成任务只打通推理及协议诊断，未跑仓库级多臂。
- **AgentGuard** 仍未接入本轮 AgentForge 工具审批或独立验证。现有授权、审批及容器限制来自 AgentForge 自己的实现。
- **PostTrainLab** 找到可用本地训练产物。保持单模型边界，本轮仅运行基座量化模型，adapter 对照未测。

## 分发与发布状态

候选 Git 历史包含原比赛团队的贡献，未发现可覆盖整个候选快照的顶层分发许可或独立重发授权。保留原 fork、其稳定分支及历史提交。第三方依赖的许可证记录在候选 `docs/phase8-components.md`，需要配合实际分发清单再次确认。候选源码压缩包限本地审阅。目标独立仓库、GitHub Release、远程重新 clone 及 hosted CI 尚未完成。[原团队仓库](https://github.com/Tanlx473/2026CityUDGHackathon) · [GitHub 许可说明](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/licensing-a-repository)
