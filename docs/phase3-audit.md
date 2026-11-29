# Agent Harness 第三阶段独立审计与修复

审计起点为 `feat/harness-engineering@954b07323c635d11d2c40593db5723a9791713f5`。三条独立审计线分别检查了生命周期、执行与工件边界及 Benchmark。发现经复核后直接进入原仓库实施。第二阶段的 76 条原始运行、两次独立复跑与检索对照实验保留。

## 审计发现与变更

| 发现 | 已实施的修复 | 验证 |
| --- | --- | --- |
| 公共验收与扩展 Benchmark 都把目标应用导入观察解释器。判分在控制端，观察源仍与被测应用共用解释器。 | `harness/probe.py` 通过真实 loopback HTTP 收集有限观察，控制端执行断言。Docker 内应用以非 root 用户启动，观察通过单独的 `docker exec` 进程完成，应用日志与观察数据分别收集。可信本机 fixture 也用单独的 Uvicorn 进程。 | 进程边界、无效或含重复帧的观察结果、Docker 无外网与清理、真实容器端到端。 |
| 旧版成功路径可在打包尾部越过截止时间或取消，拒绝候选还可能显示被拒候选的通过分数。 | 图事件、编排重试与验证执行共用截止时间守卫，ZIP 分阶段写入，发布前再次检查；恢复拒绝决策时重建原始验收结果，取消同时清理待审批状态。 | 过期、发布期间取消、旧检查点、拒绝、HTTP API 和浏览器回归。 |
| Windows 子进程的后代持有 stdout 时，线程式管道读取可阻塞进程退出。 | Windows 用 Job Object 尝试绑定并清理子进程树，使用非阻塞管道读取；Job Object 不可用时保留定向进程树清理。Linux 沿用进程组。 | 带后代 stdout 的定向超时测试，Windows/Linux 都跑实际进程。 |
| 打包和验证副本的输入边界宽松。异常报告可污染验收诊断，遗留报告会误导排障。旧 API 可以下载未完成批次。 | 应用文件白名单、普通文件与链接检查、文件/总字节预算，限制 JUnit 和覆盖率格式并清理失效报告。旧 API ZIP 仅发布已完成应用，由平台模板定义启动命令。批次读取校验目录与状态 ID。 | 合法打包、链接/预算边界、失效报告、上传限额、暂停批次拒绝 ZIP。 |
| 原版 Benchmark 把历史流水线运行成功与其公共验收混在同一字段。跨园区车牌规则缺少应能预约的对照输入。 | 扩展 v2 分别保存 `pipeline_completed`、`public_accepted`、`independent_accepted`；任务完成采用流水线成功且独立验收通过，并在预算内。记录原始耗时、成功样本耗时、超时、修复工具故障和源码/归档摘要。增加真实可预约的控制样例。 | 可控单测与基于同一干净提交的四架构确认性复跑。 |
| Docker 客户端中断和日志增长可影响资源回收与宿主存储。 | 超时先停止客户端，再回收本次唯一命名容器。观察流程在退出时回收，日志驱动设定单文件有界轮转。 | 故障注入验证只清理本次容器，实际 WSL Docker 验证日志配置与运行路径。 |

## 复验命令

普通 Python 回归和浏览器仍使用仓库已有环境。Docker runner 在本阶段增加 Uvicorn，运行部署前重新构建镜像。

```bash
python -m pytest -q
docker build -f infra/runner.Dockerfile -t agent-harness-runner:local .
HARNESS_TEST_DOCKER=1 python -m pytest -q tests/test_harness_mvp.py tests/test_observer_boundary.py -k real_docker
python -m evaluation.expanded --output runtime/audit-confirmatory --case records-process-restart --case vehicles-duplicate-across-campus --case vehicles-date-window --case repair-read-failure --repeats 1 --seed 7
```

## 实测结果

| 验证 | 结果 |
| --- | --- |
| Windows 完整 pytest 回归 | **118 通过、4 跳过**。三个 Docker 用例和一个 Windows 符号链接权限用例在 Linux 定向检查中覆盖。 |
| WSL Ubuntu、Docker Engine 28.5.2 | **6 通过**。包括真实 HTTP 观察、容器隔离、镜像固定、符号链接及端到端 fixture。镜像 ID 为 `sha256:b3fccb37461b0ea4a6f6d8f4a60b66033ea8837aee3dbee4f6417735e8779f61`。 |
| Chrome Playwright | **2 通过**。覆盖修复后审批和 ZIP 下载、生成/受控修复分组展示。 |
| 四引擎确认性 Benchmark | 共 **15 条**离线记录。manifest 为 `harness-expanded-v2`，执行源码提交 `f16a451c7f1503c1b5b37e8fdf3f948506b0277a`，工作树干净。 |

Docker 首次验证发现单日志文件的配置不能使用驱动的默认压缩。关闭单文件压缩后重新构建并复验，通过了实际容器检查。两轮结果均可复查。

| 引擎 | 确认性生成任务完成 | 独立断言 | 受控修复 |
| --- | ---: | ---: | ---: |
| 原始线性 | 0/3 | 8/15 | 不适用 |
| 加固线性 | 3/3 | 15/15 | 1/1 |
| 固定 LangGraph | 3/3 | 15/15 | 1/1 |
| 自适应 LangGraph | 3/3 | 15/15 | 1/1 |

自适应受控任务记录到实际的读工具失败，之后成功完成读操作和修复，共两轮修复、三次工具调用。受控状态由脚本化模型产生。此次只复跑受影响的样本，第二阶段矩阵的统计口径保留。真实模型没有可用凭据，未进行在线模型评测；GitHub Actions 工作流已更新，远程流程没有触发。

## 限制与解读

- 观察器与应用进程在同一容器网络命名空间，仅使用 loopback；预期断言保存在控制端。当前 Docker 隔离服务于本机执行边界，面对敌对多租户时仍需要额外的硬存储配额与分离运行环境。Docker 日志限额和每文件上限无法替代宿主文件系统配额。强制杀死整个 worker 时也不能保证 Docker 资源已经回收。
- 生成测试的 JUnit 和覆盖率仍是候选过程提供的资料。格式完整性与业务独立验收分别记录，不能用覆盖率代替独立验收。老版本内部验证语义保持历史快照原样。
- MCP stdio 仍是运维配置的可信本机进程，能力声明与空工作目录不构成操作系统隔离。项目代码索引与提供方配置面向可信操作者。
- 确认性评测样本使用冻结的既有任务，并采用新版独立观察和完成定义。应分别看新旧原始记录，不能把新旧通过率差异归因于模型能力。真实模型仍需要本机提供有效凭据与模型角色配置。
