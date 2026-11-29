# Phase 4 Context Engineering 与 Adaptive Routing

从 `feat/harness-engineering@82fa1d4` 建立 `feat/harness-context-routing`。保留 `hardening`、`fixed` 和
`adaptive` 显式入口，`engine=auto` 才启用策略切换。阶段只覆盖上下文构建、路由与独立实验。

## 设计与执行路径

- `harness/context_budget.py` 按实际序列化的用户载荷计量。已安装且能匹配模型的 tokenizer 优先，UTF-8
  字节数用于无 tokenizer 的保守预算。能否放入整个请求还取决于系统指令、结构化输出 schema、输出保留和提供方配置。
  必需需求、最新独立验收和测试诊断完整保留，预算不足立即显式失败。可选项按优先级装入，保留来源记录。
- `harness/adaptive.py` 在模型规划、修复工具选择和补丁生成三个边界使用预算。补丁的工作区版本前缀也计入。
  修复 checkpoint 保留一段有界诊断，提示保留近次记录，旧诊断用签名、计数、检查名压缩。压缩是确定性的，
  无额外模型调用。显式线性和固定流程继续使用其现有阶段提示，便于回归和做对照。
- `harness/structural_context.py` 按文件及局部符号切片，解析 Python 静态导入，保留命中或导入扩展的关系。
  `harness/knowledge.py` 从精确 Git 对象读取已提交代码。切片记录路径、行、文件摘要、提交或工作区内容版本。
  自动检索遇到 Python 文件名或下划线标识符时走结构化索引，其余查询走 FTS5。可通过
  `context_retrieval=structural` 或 `fts5` 固定检索器做对照。非 Python 内容只参与词项切片匹配，
  动态导入无法从静态依赖图得出。该策略是可解释启发式，尚未单独做端到端召回验证。
- `harness/routing.py` 从需求长度、依赖和不确定性信号、审批、知识快照与剩余预算构建特征。
  简单任务优先加固线性，较复杂但边界明确的任务可走固定 LangGraph，需修复证据或有不确定性时可选
  自适应，有独立审阅需求时可选保证执行两项并行只读审阅的分支。并行分支复用 LangGraph 的
  `Send` 与聚合节点，也使用同一套独立验收。脚本 fixture 的普通自适应策略也可能计划这两项审阅。
- `routing_policy=assisted` 将聚合特征和允许的枚举交给模型。模型看不到原始需求文本，建议需重新满足本地预算与
  审批约束。提供方调用由现有计量适配器处理。模型不可用时由规则给出初始策略。阈值是调用和时间的准入估计。
  硬约束继续由运行时 deadline、取消检查和模型调用账本执行。
- 加固或固定流程因流水线失败或独立验收拒绝时，可在预算内升级到一次自适应执行。新尝试使用独立目录，共享 run deadline
  及模型使用账本。路由检查点记录选路、尝试结果与审批中的位置。成功发布前仍需通过独立验收。
  路由不接管容器或进程级故障恢复，执行器异常返回现有 worker 的故障路径。

## 进度与恢复入口

| 模块 | 状态 | 提交 |
| --- | --- | --- |
| 上下文预算与诊断历史压缩 | 专项通过 | `75aaf26` |
| 自适应路由与策略升级 | 专项通过 | `61ef73a` |
| Git 版本结构检索与 FTS5 对照入口 | 专项通过 | `b024c05` |
| 配对路由试验与固定策略对照 | 专项通过 | `e7d9f88` |
| 规划、修复与审批路径集成 | 专项通过 | `5b513fc` |

在仓库根目录使用已安装项目依赖的 Python，Windows 回归使用 `PYTHONUTF8=1`。路由实验需本机子进程与
loopback 观察器可用。

```text
python -m pytest -q --junitxml=../phase4-windows-utf8.xml
python -m evaluation.structural_retrieval --output ../phase4-structural-retrieval.json --top-k 5 --repeats 7
python -m evaluation.phase4_routing --output ../phase4-routing-evidence --seed 17
```

真实模型试验使用路由命令的 `--mode model` 并更换输出目录，配置 `OPENAI_API_KEY`、`DESIGN_MODEL`、
`CODE_MODEL`、`TEST_MODEL`，准备项目的 Docker runner。环境缺少真实凭据时运行离线 fixture。
