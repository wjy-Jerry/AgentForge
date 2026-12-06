# AgentForge 源码面试题（100 题）

建议以本地候选 `9ee5bc8b7a7325ffe4f00dd297ce0f6e9dafcea1` 阅读。先走 `repository_cli.py` → `repository_profiles.py` → `repository_workflow.py` → `repository_patch.py` → `repository_sandbox.py`，随后读 SDK、状态、上下文和评测，最后沿每组名称定位 `tests/` 的断言。结合官方正、负控制与本轮输出预算扫描理解测试边界。

## 1–10 · 仓库任务入口

阅读 `harness/repository_cli.py`、`repository_api.py`、`repository_profiles.py`、`repository_sdk.py`。

1. 从 CLI 进入后，哪些对象保存操作员配置，哪些保存这次运行的请求？
2. Profile 的 commit 与运行请求的 task 标识分别用于什么？
3. write_roots 如何从配置传给候选补丁校验？
4. 哪些字段需要在开始模型调用前校验，哪些错误只能在仓库打开后发现？
5. CLI 与 Repository SDK 如何复用仓库工作流？
6. Repository API 中，服务端怎样避免调用方挑选任意本地工作区？
7. test_selector 影响哪个验证阶段？
8. require_approval 在配置与请求之间如何决定最终行为？
9. allow_model 关闭时，哪些确定性路径仍可执行？
10. 请求相同 task 名时，如何确定输出目录和历史状态归属？

## 11–20 · 源码版本与定位

阅读 `harness/repository.py`、`repository_context.py`、`repository_localization.py`、`structural_context.py`。

11. 打开仓库时，如何确保读的是指定 Git 对象？
12. 工作区有未提交改动时，快照包含什么？
13. 实际目录、Git 路径和模型返回路径如何规范化？
14. 可读文件和可写文件的集合何时确定？
15. Python AST 解析失败时，定位器还可以使用什么证据？
16. 任务描述的显式路径如何影响排序？
17. 为什么记录 traceback 的文件与行号能改善定位，什么时候会误导？
18. 依赖边来自哪里，动态导入会产生什么盲点？
19. 如何用独立标签验证 Recall@k 和 MRR？
20. 给定检索排序与上下文预算，支持跨文件修改需要保留哪些文件级证据？

## 21–30 · 计划、补丁与修复

阅读 `harness/repository_workflow.py`、`repository_patch.py`、`repository_reproduction.py`、`planning.py`。

21. repo controller 接受什么形式的模型计划？
22. 计划中的只读证据与可写目标怎样进入下游？
23. 精确文本锚点如何处理零次命中和多次命中？
24. 多文件 edits 中途校验失败如何保持候选原子性？
25. 如何验证模型补丁遵守计划写入范围？
26. 使用独立副本尝试备选候选时，上一轮文件如何与新一轮隔离？
27. 哪些拒绝码能帮助下一轮模型区分锚点、路径、计划问题？
28. 为什么可运行的 reproducer 需要先在 base 上观测失败？
29. 导入失败和需求断言失败分别改变哪条控制流？
30. 在什么阶段重试，什么时候耗尽修复预算而退出？

## 31–40 · 工具与隔离验证

阅读 `harness/tools.py`、`repository_sandbox.py`、`sandbox.py`、`acceptance.py`。

31. 仓库测试和独立验证分别用什么目录与输入？
32. Docker 测试的镜像标识在什么时候探测，为什么应保留实际镜像 ID？
33. 验证容器的网络、capability、PID 和挂载限制各控制什么？
34. 为什么退出码、通过计数与模型自述要分开记录？
35. 超时发生时如何定位前台与子进程清理路径？
36. public suite 全绿而独立断言失败时，控制器如何处理候选？
37. 如何确认独立测试读取的是当前候选对应的工作区？
38. Windows 与 Linux 的进程取消分别有什么断言和限制？
39. 用什么测试确保来自仓库的路径不会越出快照？
40. SDK 模拟运输、真实容器回归和官方 benchmark 各能回答什么问题？

## 41–50 · Native SDK、DAG 和持久化

阅读 `harness/sdk.py`、`runtime_store.py`、`dag.py`、`dag_journal.py`、`workflow_backend.py`。

41. `ModelReply` 的 `ToolCall` 和 `Final` 进入哪些分支？
42. SDK 对工具参数做了怎样的校验，校验失败是否扣工具预算？
43. DAG 检查缺失节点和环路的目标是什么？
44. 同时 ready 的节点如何决定能否并行执行？
45. 哪些状态保存为 checkpoint，哪些进入事件日志？
46. 恢复时如何匹配 run ID 和运行版本？
47. 工具已有外部副作用但尚未提交日志时，哪些操作可安全重放？
48. 外部效果与 SQLite 事务之间如何设计幂等键？
49. LangGraph 适配器和 Native 后端的可观察语义怎样对照？
50. 升级状态 schema 后，如何验证旧运行能够恢复或明确拒绝？

## 51–60 · 上下文工程

阅读 `harness/context.py`、`context_budget.py`、`repository_context.py`、`retrieval_iteration.py`。

51. 把上下文分成哪些必要段和可选段？
52. 为什么要把系统提示词和输出留量纳入 dispatch 前的 budget？
53. 必要证据已经溢出时，系统在哪一步终止？
54. 同一文件的重叠窗口怎么去重，去重会损失什么？
55. 如何区分上下文字符计数、估算 token 和供应商真实 usage？
56. 按任务定位轮次追加上下文时，如何验证每轮的收益？
57. 遇到大文件时如何保留符号附近的原始行号？
58. 错误反馈注入多少内容，在什么情况下应只传拒绝码？
59. 省 token 与通过验证各自需要什么证据？
60. 如何构造对照以测量压缩效果，避免把检索差异带入？

## 61–70 · 记忆、Skills 与 MCP

阅读 `harness/experience.py`、`experience_policy.py`、`memory_langgraph.py`、`skills.py`、`mcp_registry.py`、`mcp_tools.py`。

61. 长期记忆的 namespace 和 commit 键分别约束哪个风险？
62. Memory Off、On 和 Auto 的读取策略差异是什么？
63. 路径、符号和测试反馈中，哪些适合形成可重用的经验？
64. 写入经验前应依赖什么终态证据？
65. 迁移评测如何避免同任务答案从 Memory 进入 prompt？
66. Skill 通过什么选择条件加入当前任务？
67. 如何约束 Skill 来自固定目录并控制注入大小？
68. MCP 工具列举、绑定和实际调用如何区分权限？
69. MCP 超时后，哪个组件负责关闭或回收传输？
70. 返回的数据怎样与 repo/commit/snapshot 核对？

## 71–80 · 配额、审批、追踪

阅读 `harness/model_gateway.py`、`provider_routes.py`、`persistence.py`、`tracing.py`、`trace_replay.py`、`evaluation/phase6_budget.py`。

71. 请求发送前为什么要做 reservation？
72. 供应商实际 token 与预留量怎样结算？
73. 网络超时后没有 usage 时，如何保持账本保守？
74. 模型选择需要考虑哪些能力和健康状态？
75. Run 时间预算如何传给单次请求，避免阶段重置总上限？
76. 审批时保存了什么状态，由哪个后续调用恢复？
77. 修改候选或更换工作区后，如何防止复用陈旧批准？
78. 如何关联 repository、MCP、模型和验证的 span？
79. 诊断事件省略了哪些原始字段，如何兼顾复盘与机密性？
80. Replay digest 不匹配时应怎样终止，为什么需要独立断言？

## 81–90 · 竞争版本与消融

阅读 `harness/retrievalforge_client.py`、`evaluation/effectiveness_runner.py`、`industry_study.py`、`v2_study_plan.py` 及 `docs/engineering-freeze.md`。

81. 哪些版本在比赛 fork 上可验证，较新的实验候选来自哪里？
82. 为什么同时保留稳定展示版本与实验候选？
83. RetrievalForge 如何绑定仓库版本并检查返回快照？
84. RetrievalForge 失联后，如何测试 fallback 与不可用状态？
85. 已有 A/B/D 工作流分别改变哪些变量？
86. B 与 D 的差异怎样解释，运行模型不同时会有何混淆？
87. 只关闭 repair 时，如何从指标中区分重试成功与首轮成功？
88. 重启后为什么把首个 attempt 固定为主分析样本？
89. 如何分别报告预算拒绝、前置失败、有补丁未评分和已评分未解决？
90. 历史五臂研究为何不能给出能力提升结论？

## 91–100 · 官方评测和发布

阅读 `evaluation/swe_lite_manifest.py`、`v11_swebench.py`、`v11_swebench_grade.py`、`swe_lite_score.py`、`.github/workflows/tests.yml`。

91. SWE-bench 清单暴露哪些字段，哪些字段必须留在评分侧？
92. 选任务为什么需要 seed、dataset revision 和 base SHA？
93. 官方 JSONL 的三个关键字段是什么？
94. 为什么 scorer 要重算 Arrow 文件和 manifest 任务选择？
95. 评分器如何处理额外任务 ID、多组模型标签和重复预测？
96. 为什么本轮 grader 使用本地锁定 JSON，并保留原官方判据？
97. 为什么官方参考补丁必须读取 `resolved_ids`，空补丁则应读取 `empty_patch_ids`？两种回执各能验证哪一段评分链路？
98. 如何在缺失候选时报告冻结分母、提交分母和已评分分母？为什么空补丁没有容器测试结果？
99. Hosted CI 中哪些检查用独立断言，哪些仍需另跑官方评测？
100. 为什么上游公开 fork、作者归因、第三方依赖许可和独立源码分发授权分别需要证据？
