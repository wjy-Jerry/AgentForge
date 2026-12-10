# AgentForge 架构与验证

```mermaid
flowchart LR
    Input["公开 issue 和固定 Git 提交"] --> Import["Repository 只读导入"]
    Import --> Context["本地检索 / RetrievalForge 版本绑定"]
    Context --> Workflow["规划、读取、编辑与验证循环"]
    Workflow <--> Model["模型网关与请求预算"]
    Workflow --> Validate["范围检查与原子锚点编辑"]
    Validate --> Sandbox["任务容器与公开回归"]
    Sandbox --> Workflow
    Workflow --> Checkpoint["任务检查点 / 写意图日志"]
    Workflow --> Telemetry["事件、用量与 OTLP"]
    Workflow --> Patch["通过本地门槛的预测 diff"]
    Patch --> Score["独立 SWE-bench 评分"]
    Private["评分端专用数据和镜像"] --> Score
    Score --> Report["官方结果与配对分析"]
    Telemetry --> Report
```

## 运行与恢复

- `harness.repository_workflow.run_repository` 使用固定 Git 对象加载源码，结合检索证据与有界的工具反馈规划编辑。步骤 ID 保持原有校验规则。明确的 ID 说明进入模型规划提示。编辑仍需满足写范围、精确锚点及候选版本约束。
- 任务 profile 的 `source_file_limit` 默认 800，操作员可指定最多 1,200 个已跟踪源码文件。单文件大小、全树字节、结构索引、候选测试目录和可写范围继续独立校验。这项配置会参与 profile 修订标识。
- 公开基线、独立验证均可比较时，报告新出现的 pytest 内部错误，且公开堆栈指向候选改动的源码，交给原有有界修复流程。该路径仍要求完整候选复验。其他不可比较结果仍由基础设施错误处理。
- `harness.dag_journal.run_checkpointed` 使用运行 ID 对应的 SQLite 文件锁，并在外部写动作前持久化意图。写动作执行后抛错时，当前调用可获得原异常类型，下一进程看到待核对的写结果。删除任务或将其改为只读时也检查旧日志。此语义依赖调用者为外部系统提供可核对的提交状态。不同运行 ID 的工作区和外部资源仍需要调用者独立命名。
- `MeteredAdapter` 将请求的实际用量记录到对应网关 span。OpenTelemetry 通过 `HARNESS_OTLP_TRACES_ENDPOINT` 由操作员开启。模型、输入与输出 token、缓存 token 和已配置价格估算均通过字段表达。跨调用读取全局最新记录会在并发时混淆响应归属。

## Sandbox

仓库 runner 逐次创建任务容器，使用固定镜像 ID、独立进程与文件系统、只读源挂载、只读 rootfs、临时工作目录、无网络、非 root UID、清空 capabilities、禁止权限提升及有限的 CPU、内存、交换空间和进程数。超时后杀死控制进程并按容器名强制清理，清理结果无法确认时报告失败。普通 Docker 使用宿主内核，适用于已控制信任级别的验证任务。长期服务还需要控制面崩溃后的容器回收。

操作员可在仓库 profile 中设置 `"container_runtime": "runsc"`，或给开发评测 CLI 传 `--runtime runsc`。运行前检查 Docker 已注册该名称，执行时显式传入 runtime。注册表示配置可见。隔离与兼容性要通过真实启动、文件系统、网络、限制和退出测试确认。gVisor 的用户态内核可减少直接访问宿主内核的范围。评估时需记录启动开销、Linux syscall 兼容性、公测通过率以及资源限制与取消清理。 [gVisor 安全模型](https://gvisor.dev/docs/architecture_guide/security/) · [Docker 配置](https://gvisor.dev/docs/user_guide/quick_start/docker/)

## 本地入口

```bash
python -m pytest -q tests/test_ready_dag.py tests/test_repository_sandbox.py tests/test_repository_workflow.py tests/test_effectiveness_runner.py tests/test_industry_trace.py
python -m evaluation.effectiveness_runner --help
python -m evaluation.swe_lite_score --help
```

冻结开发任务的重放需要对应 Git 对象、公开 issue、runner 镜像 ID、模型权重与本地推理服务。将预测 diff 交给独立 scorer；参考补丁、测试补丁、评分数据和原始测试日志留在评分工作区。分析以冻结入组任务为分母，区分未提交、已评分未解决、评分未完成和已解决，并保留生成侧失败类型。只有实际评分或任务计数的一部分可用时，应同时显示缺失范围。 [SWE-bench 官方评分指南](https://www.swebench.com/SWE-bench/guides/evaluation/)
