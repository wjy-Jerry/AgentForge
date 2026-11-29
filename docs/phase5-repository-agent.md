# Phase 5 Repository-Level Coding Agent

开发从 `bf80374` 开始，独立分支为 `feat/harness-repository-agent`。仓库任务采用单独的 API、队列目录和请求模型，沿用模型计量、预算构建、路由特征和存储审批机制。规格生成 API 仍使用原先的请求模型。

## 架构和数据流

```mermaid
flowchart LR
    API[CLI 或受认证的 FastAPI] --> Queue[SQLite 队列与审批]
    Queue --> Worker[仓库控制端]
    Profile[本地运维配置] --> Worker
    Git[固定 Git 提交] --> Snapshot[受限快照和 Repository Map]
    Snapshot --> Worker
    Worker -->|受预算约束的片段| Model[学校模型]
    Model -->|经 schema 验证的 DAG 和编辑| Worker
    Worker -->|候选快照只读挂载| Docker[离线 Docker pytest]
    Hidden[独立验收文件] --> Docker
    Docker -->|公开诊断与隐藏验收计数| Worker
    Worker --> Review[只读审阅与补丁校验]
    Review --> Queue
    Queue -->|批准后| Patch[Git 补丁与执行报告]
```

1. `harness/repository.py` 从本地 Git checkout 或 bare 仓库读取精确 SHA-1 版本的 blob。快照沿用原始字节，不写入原仓库、不包含未提交文件、没有 `.git`。导入限制 UTF-8、可移植路径、文件数、文件大小和总量，排除凭据形态路径，对符号链接和子模块拒绝导入。Repository Map 记录 Python 符号、静态导入、配置和测试入口。结构化检索复用 Phase 4，按需回退 FTS5。
2. `harness/repository_workflow.py` 先执行原始测试和独立验收，再路由。简单任务可走线性，固定图和自适应图共享阶段节点，自适应支持按实际证据重规划，复杂依赖场景可选择两项并行只读审阅。模型建议通过结构化枚举进入本地准入判断。低成本策略可在失败后升级一次，重用原 deadline 和模型账本。
3. 规划模型提取验收表述和依赖 DAG，选择列表、读取、检索、依赖查询等工具。每次取证按 Token 预算和来源组装，应用层选择经过 Pydantic 校验。配置的 DeepSeek 端点走 OpenAI 兼容 Chat Completions JSON 模式。本阶段使用应用层结构化工具选择，未验证提供方原生 Tool Calling。若本地没有适配 tokenizer，按 UTF-8 字节保守裁剪提示载荷，提供方 Token 另按响应计量。
4. `harness/repository_patch.py` 只接受当前 workspace 版本和计划声明路径的精确 Python 文本编辑。文件新增、删除为运维配置选项，默认关闭。原有测试、配置和依赖清单冻结。每组编辑先验证再写入下一候选快照。失败候选留在独立运行目录，升级时可以从原始快照重新开始。经验证的统一 Git diff 有摘要，审批期间可预览，审批前下载接口不会发布。
5. `harness/repository_sandbox.py` 使用固定镜像 ID、固定 pytest 入口和资源上限。容器关闭网络，应用用户为非 root，候选和验收源只读，测试写入有配额的容器 tmpfs。Docker 环境采用显式允许列表，模型凭据只由控制端加载。公开测试报告记录基线失败、候选新失败和收集诊断；独立验收只回传结果计数，验收文件及失败内容不进模型提示。
6. 控制端在每个可恢复阶段写入状态，并在 SQLite 中记录调用、结果和审批。审批恢复无需再次调用模型或执行仓库代码，发布前校验候选补丁 SHA-256。Worker 进程在模型调用中断时采用已有账本的保守预算，部分调用可能无法取得用量。公开测试收集错误若由候选引入，进入修复反馈，缺失有效报告的执行异常进入终止路径。

## 运行

运维 profile 文件放在仓库工作树之外。参考交付证据中 `tasks/profiles.json`。其中 `source` 是外部本地 Git 仓库，`hidden` 是独立的单个 pytest 文件，`commit` 必须为完整 SHA-1，`write_roots` 指明可写包路径。相对路径按 profile 文件解析。只有已核准外发的部署配置才设置 `allow_model=true`。GitHub Issue 可提供已批准外发的标题与正文，配置和 API 入口不接受外部 URL 作为自动拉取命令。

```powershell
$env:PYTHONUTF8 = "1"
$env:PYTHON_DOTENV_DISABLED = "1"
..\review-venv\Scripts\python.exe -m pytest -q --basetemp=../p5-test-temp
```

真实运行须使用可用的本地 Docker daemon 和 runner 镜像。Windows Docker CLI 不可用时，可以在 WSL 的同一 checkout 中运行。
本次使用 Docker Engine 28.5.2。控制端从当前项目 `.env` 读取已配置模型，真实命令不设置 `PYTHON_DOTENV_DISABLED`。

```bash
python3 -m harness.doctor --require-docker --probe-model
git clone --depth 1 --branch v10.8.0 https://github.com/more-itertools/more-itertools.git phase5-more-itertools
python3 -m harness.repository_cli --profiles /path/to/profiles.json --root /path/to/runtime run sliced-size --engine adaptive
python3 -m harness.repository_cli --profiles /path/to/profiles.json --root /path/to/runtime run chunked-exact
python3 -m harness.repository_cli --profiles /path/to/profiles.json --root /path/to/runtime report RUN_ID
# 检阅待审补丁后，由操作者执行
python3 -m harness.repository_cli --profiles /path/to/profiles.json --root /path/to/runtime approve RUN_ID
```

Web 部署时为 API 和 worker 设置同一个 `HARNESS_ROOT` 与 `HARNESS_REPOSITORY_PROFILES`。API 需要单独配置
`HARNESS_REPOSITORY_API_TOKEN`，推荐绑定本机。React 仓库任务面板支持 bearer 登录、任务提交、执行事件、待审补丁预览、
批准、拒绝和已批准补丁下载。学校模型密钥与 UI 访问令牌是两个用途独立的配置。

## 验证、恢复和能力边界

- 稳定基点 `bf80374`，仓库导入 `3f70646`，沙箱 `5fb62d0`，闭环 `b5d6a61`，前后端 `211d3fb`，候选收集错误分类 `866dd2b`。完整回归和线上复验原始结果随交付保存。
- 真实任务基于 [MIT 许可的 more-itertools v10.8.0](https://github.com/more-itertools/more-itertools/tree/v10.8.0)，固定于
  `8c1a6ef241b51ff055e89219f050ccf4f15f37f6`。独立验收在修改前后各执行一次，模型看不到验收代码和参考补丁。
- 初始范围为依赖已在镜像的 Python 仓库。动态导入、构建后生成的文件、需要联网安装或额外服务的项目，无自动支持。AST 编译检查只能验证语法。隐藏 Python 测试由控制端定义，测试会在容器中导入候选代码，这一模式无法对敌对代码提供不可伪造的验收证明。
- [SWE-bench](https://github.com/SWE-bench/SWE-bench) 接入可以复用 Git 补丁输出。官方成绩需用其独立镜像、数据集实例和官方 harness 重放预测。当前仓库任务为自建验证，未运行官方评测。
- Windows 一轮测试使用短 `--basetemp`，用于避免托管沙箱嵌套目录导致的 Git 路径长度问题。价格未配置，线上报告不估算费用。

## 真实模型运行

环境探测确认 `CS/DeepSeek-V4-Flash-FP8` 的学校兼容端点可返回结构化 JSON 和用量，探测为 1 次调用、
80 个输入 Token、7 个输出 Token。真实仓库实验使用同一模型与 WSL Docker runner，成功候选的上游 pytest 均执行
20,562 项，其中 20,561 项通过、1 项跳过。两份待审候选均通过对原始 Git 工作树的
`git apply --check`，工作树保持干净，控制端需要操作者批准后才会发布 `change.patch`。

| 任务和尝试 | 结果 | 调用 | 输入 / 输出 Token | 执行时间 |
| --- | --- | ---: | ---: | ---: |
| `sliced-size` 单文件修复 | 独立验收由 1/7 通过提升至 7/7，待审批 | 2 | 7013 / 304 | 39.92 s |
| `chunked-exact` 初次跨文件尝试 | 候选引入导入错误，两处公开测试收集出错 | 4 | 12686 / 766 | 35.05 s |
| `chunked-exact` 收集诊断修复后的尝试 | 模型两次提出计划外文件修改，写入前拒绝 | 4 | 11827 / 2704 | 64.42 s |
| `chunked-exact` 最终复验 | 自动选并行审阅，独立验收由 0/3 提升至 3/3，待审批 | 4 | 12300 / 982 | 50.53 s |

首轮候选把 `chunked_exact` 加入了导出项，却没有定义函数，并在包入口导入，暴露了基础设施故障分类过宽。
新增候选收集回归分类和公开诊断反馈后，定向测试证实
可以重规划并恢复。后续失败暴露模型会把同一需求中的其他文件塞进当前任务步骤。控制端继续原子拒绝，
增加一步受同一预算约束的纠正机会，并向模型明确当前调用的可写路径。最终线上复验一次完成补丁，
没有触发任务内修复轮次。任务内失败后修复成功、策略升级、审批拒绝和通过后的发布由离线回归覆盖。

两种成功的上线任务都使用了规划、结构化工具选择、补丁生成、Docker 测试和代码审阅。
未做大规模矩阵或真实模型辅助路由对照，未统计价格。保留早期失败数据，避免把跨提交复验混为同一次完整自动修复。

Windows 最终全量回归为 **171 项通过、5 项跳过**，耗时 174.41 秒。Chrome 使用固定 API 响应的界面回归
1 项通过，真实 FastAPI 与 SQLite 定向回归 3 项通过，React 生产构建通过。保留完整 JUnit 与浏览器回执。
WSL 定向复验为 **16 项通过**，耗时 28.52 秒，覆盖 Windows 跳过的四项真实 Docker 测试和一个符号链接限制。
