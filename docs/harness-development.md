# Agent Harness 开发记录

历史基线为 `b07b9350319807d3ad0f45df2e7305e4775620f1`，加固基线为 `e33724f68247562a11408b4a35d5f491be870e45`。升级在 `feat/agent-harness` 实施。

## 阶段一　固定图与独立验收

编排节点复用加固版 Agent、验证器和重试行为。LangGraph 负责固定边、节点失败路由和 SQLite checkpoint。应用数据库接受 Run 并保存可回放的事件，由独立 Worker 领取。外部验收从候选应用的隔离副本调用 API，无需信任候选生成的 pytest 断言。React 通过 SSE 展示事件并用 REST 获取摘要和下载。

原平台无模型时曾用通用模板响应任意规格。普通入口现在会中止无模型的任意规格，正式模型调用使用严格模式，离线入口提供固定任务。Windows 符号链接用例仅在 `WinError 1314` 时跳过，Linux CI 继续执行原断言。首次回归为 **55 通过、1 跳过**。TestClient 在默认 Windows 执行沙箱会阻塞，本地实测使用无模型密钥的受控执行环境。Docker 镜像和 opt-in 集成测试已纳入 Linux CI，当前工作站没有 Docker daemon。

```bash
python -m pip install -r requirements.txt
python -m uvicorn harness.api:app --host 127.0.0.1 --port 8010
python -m harness.worker
cd web
npm ci
npm run dev
```

API 和 Worker 需要从同一项目目录启动，或提供相同的 `HARNESS_ROOT`。默认在 `runtime/harness` 保存 SQLite、运行目录和工件。界面默认只提供注册任务的离线 fixture，旧 Streamlit 仍适用于旧接口。Docker 路径可通过 `docker build -f infra/runner.Dockerfile -t agent-harness-runner:local .` 构建，用 `python -m harness.worker --docker` 对 fixture 启用。真实模型路径始终使用 Docker。

## 阶段二　证据驱动修复与多引擎评测

计划从结构化模型输出或离线任务生成。执行器校验依赖、按可执行任务调度，并向只读 Review 子图传入独立查询。失败时将外部断言、pytest 诊断及同版本代码片段交给 Reflection。工具按明确 schema 读取源码或应用带基线哈希的局部替换。每个候选有独立副本、原测试、diff 和结果收据，验收通过才发布候选。

第一次修复测试正确生成了 diff，但候选验证报错。验证依赖的设计清单属于上游工作区，候选只复制了应用文件。现在显式复制必要的不可变设计清单，再执行原有验证器。受控缺陷从独立验收 2/3 恢复到 3/3，原测试字节保持一致。第一轮车辆评测还发现验收共享状态会使第二条用例重复同日车牌。现在每条独立验收从新的应用副本开始。

```bash
python -m evaluation.runner --output runtime/eval-offline --repeats 3
python -m evaluation.runner --output runtime/eval-repair --tasks records --engines hardening fixed adaptive --repair-demo
python -m evaluation.runner --output runtime/eval-model --mode model --repeats 3
```

标准矩阵从 Git 提交导出原始和加固基线，与当前固定图、自适应图使用同一外部验收。受控缺陷矩阵用当前三条执行路径和同一个脚本化模型。模型模式需要 `OPENAI_API_KEY`、三个阶段模型配置和 Docker 镜像。每次运行写 manifest、JSONL、独立验收和事件，离线 Token 字段保持空值。历史模型评测把实际验证器放在容器运行，基线模型调用在框架进程计量。当前未执行真实模型矩阵。

## 阶段三　恢复、代码知识库和全栈控制面

Worker 执行期间持有每个工作区独立的 SQLite 写锁。进程终止会释放锁；另一个 Worker 可以领取遗留运行，固定图和自适应图从 checkpoint 继续。修复先落盘结果收据，再提交图状态，恢复时可复用已完成候选。模型请求发出和返回分别记录，中断的请求占用预算并标记用量未知，提供方请求仍按至少一次语义处理。SQLite 方案面向同机本地文件系统。

独立验收通过后，可配置 LangGraph interrupt 等待审批。API 将暂停状态持久化，批准或拒绝通过命令恢复图；取消消息由 SQLite 传递给 Worker，等待 Docker 或可信本地子进程的操作可以被中止。同步模型请求在提供方调用返回或超时后响应取消。React 按事件 ID 消费运行流，查看状态、候选 diff 和可下载工件。

代码知识库仅索引固定 Git 提交中的选定文本文件，按 AST 符号与行段建立 FTS5 索引。结果有提交、路径、行号和 SHA-256。自适应请求传入 `source_commit` 后，计划器会收到该版本的引用和已验证记忆，生成候选仍单独检索当前工作区。项目记忆只在独立验收通过后更新，不跨提交读取。

```bash
python -m harness.knowledge "_execute_node_once" --ref b07b9350319807d3ad0f45df2e7305e4775620f1
python -m pytest -q
cd web
npm run build
npx playwright install chromium
npm run test:e2e
```

可以把 `HARNESS_BENCHMARK` 指向已有评测目录，控制台会读该目录里的 manifest 与 summary。真实模型入口是 `POST /api/v1/runs`，请求体可使用 `{"engine":"adaptive","task":"records","mode":"model"}`；模型评测仍由 Benchmark CLI 执行。该 FastAPI/React 控制面以本机单租户为部署目标，应绑定回环地址。已提供 Docker 执行器与 Linux CI 集成测试；多租户授权、跨主机 PostgreSQL 调度及语义向量检索留给部署扩展。

## 2026 年 11 月 29 日离线评测

代码提交 `ae0804cf480e64c14a7ed01a8f99f9b18ee62b18`，Windows 与 Python 3.13.1。标准矩阵固定两个公开规格，每项重复三次，种子为 7。

| 引擎 | 完成任务 | 独立测试通过 | 中位时间 | P95 |
| --- | ---: | ---: | ---: | ---: |
| 原始线性流程 | 0/6 | 0/15 | 5.679 s | 6.674 s |
| 固定提交加固基线 | 6/6 | 15/15 | 5.905 s | 6.274 s |
| 固定 LangGraph | 6/6 | 15/15 | 5.712 s | 5.975 s |
| 自适应 Agent | 6/6 | 15/15 | 5.778 s | 5.890 s |

当前线性、固定图及自适应图在额外的脚本化缺陷矩阵中均恢复 3/3。三条路径的中位耗时分别为 13.647、13.388、15.791 秒，自适应路径执行额外的候选检查。真实模型未执行，离线 usage 字段为空。P95 是小样本观测值，耗时包含不同的执行路径和历史解释器启动开销。

Edge 浏览器 E2E 实测通过，覆盖创建任务、查看修复、审批、下载 ZIP。代码库检索从原始提交索引 25 个文件，定位到 `app/orchestrator/engine.py` 中的 `_execute_node_once`。平台定义的公共验收目前通过 TestClient 加载同一验证子进程中的应用。对敌对代码的密封评测需要独立 grader 和进程隔离。

最终平台回归 **65 通过，2 跳过**，运行 158.19 秒。两个跳过分别为本机无执行条件的 Docker 集成和 Windows 符号链接权限用例。React 生产构建通过，Edge Playwright 端到端 **1 通过**。另以原始 commit 作为知识源执行记录任务，运行事件包含代码检索，独立验收通过后数据库成功写入该 commit 的项目记忆。
