# Agent Harness 工程审计与技术决策

审计基线为 `20afc60cd6917e35e672b834bec0a7f8eb09a68d`。升级分支为 `feat/harness-engineering`。

## 审计与实施顺序

| 现有能力 | 观察到的问题 | 选择 |
| --- | --- | --- |
| 自研三步编排、固定图、自适应图 | 三条产品运行路径职责明晰。自适应图虽然校验依赖，审阅仍逐个执行，单一检索结果的作用有限。 | 保留线性基线与现有 Agent。在同一图内并行执行只读审阅，单写者拥有候选修改，聚合时按计划顺序合并。 |
| OpenAI 协议适配 | Responses 和 Chat Completions 已接通。调用次数可记录，可恢复限流、缓存计价和部分未知使用量需明确语义。 | 继续复用 SDK 和适配器。测试真实协议的序列化与解析，使用本地传输返回受控响应。框架负责重试、预算与计价。 |
| SQLite 工作区锁和检查点 | 审批空等消耗执行预算。检查点不能证明文件副作用和已发送模型请求已提交。 | 持久化活动时间及请求记账。审批不计执行时间，失联恢复沿用外部请求预算。候选优先读收据。 |
| 工具与执行隔离 | 局部补丁已做路径、哈希校验。没有按运行声明的工具权限和调用次数。Docker CLI 存在不能代表 daemon 和镜像可用。 | 在工具实际调度前检查授权并预记尝试。启动前检查镜像 ID。CI 直接验证容器权限和网络属性。 |
| 验收与 Benchmark | 原公共验收脚本与目标应用在同一验证子进程。两类 fixture 证明链路但无法覆盖多样需求。 | 扩充独立契约，按已交付功能和参与运行分组。扩展评测将结果比较留在候选进程外，保留公开冻结留出。 |
| 代码检索与工具生态 | 既有 FTS5 有来源定位，缺可复现实验。新增 MCP 可能引入任意命令启动、远程工具信任及跨版本上下文污染。 | 使用同一提交和查询集比较显式语义基线。MCP 先接单一运维可配的只读上下文入口。保留本地 FTS5 和工具为默认路径。 |

实施顺序是锁定稳定提交与独立分支，保留通过的测试，再同时推进图编排、工具及检索和评测数据。集成前跑各模块定向测试，随后对冻结代码运行四架构矩阵和浏览器端到端测试。真实模型与 Docker 的状态由环境预检确定。

固定工作流适合交付物和依赖稳定、数据需要按阶段追踪的任务，成本路径也更容易预估。自适应引擎适合实现路径未知、需要分支取证和迭代修复的任务，依赖计划校验、工具边界和停止条件。四架构结果应同时看场景、验收分母和时间，框架名称无法解释同一任务的差异。

## 执行边界与部署

本地源码安装与 Web 构建沿用 README。先从同一仓库根目录启动 FastAPI 与 Worker，再用浏览器控制台提交离线 fixture。

```bash
python -m harness.doctor
python -m uvicorn harness.api:app --host 127.0.0.1 --port 8010
python -m harness.worker
```

真实模型由进程环境提供 `OPENAI_API_KEY`、`DESIGN_MODEL`、`CODE_MODEL`、`TEST_MODEL`，兼容网关使用可选 `OPENAI_BASE_URL`。密钥不进入验证子进程、提示词、实验 manifest 或仓库。Docker 镜像需在同一个 Docker context 中构建并通过预检。

```bash
docker build -f infra/runner.Dockerfile -t agent-harness-runner:local .
python -m harness.doctor --require-docker
# 按需显式检验所配置模型，会产生一次小请求
python -m harness.doctor --probe-model
HARNESS_TEST_DOCKER=1 python -m pytest -q tests/test_harness_mvp.py -k real_docker
```

当前容器限制是无网络、非 root、只读根、全 capability 丢弃、NoNewPrivileges、独立 PID/IPC 和资源限额，只有每次执行的工作副本可写。容器共享系统内核，绑定目录的容量由宿主机文件系统管理。平台仍按单机可信操作者部署，不应把旧版接口或本地开发控制面直接暴露给多租户。

## 预算、成本与追踪

API 的 `model_call_limit` 计所有提供方传输尝试，SDK 的自动重试关闭。连接错误、408、429、部分 5xx 最多再试一次，退避和请求超时都受墙钟约束。业务断言失败由图的修复路径处理。模型响应后的 usage 用于可选 Token 和成本准入。提供方未返回足够用量时，有约束的运行停止继续准入；单次在途请求仍可能跨过软上限。对正在等待提供方的调用，取消在请求返回或超时后生效。

`HARNESS_PRICING_FILE` 由操作者指向带版本的模型价格表。每百万 token 的 `input`、`output` 必填，`cached_input` 可选。项目不内置报价，下例是字段结构，数值为测试夹具。

```json
{
  "version": "example-for-tests",
  "models": { "fixture-model": { "input": "2", "cached_input": "1", "output": "8" } }
}
```

响应模型或对应费率未知时，成本记录为空。请求开始和完成事件共用调用序号，执行器用 span ID 关联开始、完成、退出码和延迟。工具事件另有候选轮次与调用序号。可通过 `GET /api/v1/runs/{id}/trace` 排查，SSE 仍提供全部运行事件，按事件 ID 续传。

架构依据包括 LangGraph 的状态图和 Send、Docker 非特权执行及 MCP 协议能力协商。 [LangGraph Graph API](https://docs.langchain.com/oss/python/langgraph/graph-api) · [Docker Engine 安全机制](https://docs.docker.com/engine/security/) · [MCP 规范](https://modelcontextprotocol.io/specification/latest)
