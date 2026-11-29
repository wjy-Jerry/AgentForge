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
