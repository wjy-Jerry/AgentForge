# Phase 7 开源记忆组件验证

## 实测结论

AgentForge 继续使用 SQLite 与 FTS5 管理可更新的证据记忆。第三方对照复用 LangGraph 官方 `SqliteStore`，将受控实验快照存成一个有界的 JSON 文档。命名空间、来源和检索规则在控制端校验，`put` 的 `index` 显式设为 `False`。该路径在当前依赖中可运行，无额外服务、Embedding 或推理费用。LangGraph 的 checkpointer 继续承担任务内恢复。 [LangGraph 记忆文档](https://docs.langchain.com/oss/python/langgraph/add-memory) · [SqliteStore 源码](https://github.com/langchain-ai/langgraph/blob/main/libs/checkpoint-sqlite/langgraph/store/sqlite/base.py)

LangMem 0.0.30 安装在项目虚拟环境之外的隔离依赖目录中，与 LangGraph 1.2.24、checkpoint-sqlite 3.1.3、LangChain 1.5.2、LangChain Core 1.8.5、Trustcall 0.0.39 及 Windows Python 3.13.1 组合验证。用官方 `create_manage_memory_tool` 创建 2 条合成记录，关闭 Store 后由第二个 Python 进程用 `create_search_memory_tool` 恢复。第二命名空间读到 0 条，使用无索引 Store 搜索无关关键词却仍返回原命名空间的 2 条，表明该配置没有内容相关性排序。兼容性探测为 1.905 秒，主动禁用了套接字连接和追踪，提供方和 Embedding 请求均为 0。 [LangMem API](https://langchain-ai.github.io/langmem/reference/tools/) · [LangMem 工具源码](https://github.com/langchain-ai/langmem/blob/main/src/langmem/knowledge/tools.py) · [固定发布包](https://pypi.org/project/langmem/0.0.30/)

LangMem 管理器可接受 LangChain `BaseChatModel`，内部可通过 Trustcall 提取，也支持独立查询模型和后台反思。AgentForge 的计量边界是既有 `MeteredAdapter`，LangMem 的模型管理层没有接入此账本。官方工具在此阶段只用于兼容性探测。产品写入仍由独立证据和运行权限约束。学校模型目录实测仅返回 1 个可见模型，未发现可用的 Embedding 模型 ID，目录查询未发起推理。学校已验证的聊天接口本身无法证明该网关或该模型具备向量生成能力，因此本阶段使用本地检索路径。 [LangMem 提取实现](https://github.com/langchain-ai/langmem/blob/main/src/langmem/knowledge/extraction.py) · [DeepSeek Chat Completions 文档](https://api-docs.deepseek.com/api/create-chat-completion/)

## 对照与工程选择

| 组件 | 数据和生命周期 | 检索、计量与部署判断 |
| --- | --- | --- |
| LangGraph Store | 以命名空间和键定位 JSON 值。SQLite 或 Postgres 可持久化。图 checkpoint 和跨线程 Store 用不同接口。 | 可配置 Embedding 索引。当前无向量模式直接持久化快照，无新增依赖或推理调用。产品用例与配置兼容性由控制端验证。 |
| LangMem | 长期记忆工具封装 Store。结构化提取、更新、查询和反思可由模型驱动。 | 兼容性实测通过。无索引检索需要控制端补充排序。直接启用管理器需额外适配预算和来源审核。 |
| Mem0 Open Source | 用户、Agent 和运行 ID 组织记忆。支持自动抽取、历史更新和存储配置。 | LLM、Embedding 以及向量库为独立的配置及调用边界。作为备选，需要受控 provider 工厂或统一预算桥接，且当前本地关键词基线已经覆盖初始检索需求。 |
| Letta | 核心记忆块有标签和大小限制，可附到 Agent。归档记忆有独立访问路径。当前公开仓库导向 Letta Code，包含文件式记忆实现。 | 其运行时、存储和自管理记忆适合整体 Agent 方案。为获取受证据约束的项目经验引入第二套运行时会提高集成与预算验证成本。 |
| OpenHands SDK | 会话事件可持久化和恢复。上下文 condenser 可保留、压缩或丢弃事件，也可用 LLM 汇总。项目知识可由 skills 提供。 | 借鉴会话和上下文独立于长期知识的思路。现有 checkpoint 和上下文压缩已覆盖本阶段需要。LLM condenser 会产生需单独计量的模型请求。 |
| Aider | 按预算生成仓库地图，以代码符号和引用关系排序，必要时总结聊天历史。项目惯例可通过指定文件保持。 | 借鉴 repo map 和当前源码优先的设计。聊天总结与惯例文件没有本项目需要的独立验收证据链、Git 适配和实验分区。 |

资料包括官方接口和实现源文件。LangGraph 与 LangMem 的精确版本见下节。其他项目用于源码与架构比较。 [Mem0 Open Source 文档](https://docs.mem0.ai/open-source/overview) · [Mem0 provider 与记忆管理源码](https://github.com/mem0ai/mem0/blob/main/mem0/memory/main.py) · [Letta 核心记忆](https://docs.letta.com/v1-sdk/memory/memory-blocks) · [Letta 归档](https://docs.letta.com/v1-sdk/memory/archival-memory) · [Letta 官方仓库迁移说明](https://github.com/letta-ai/letta) · [Letta Code 记忆提示源文件](https://github.com/letta-ai/letta-code/blob/main/src/agent/prompts/letta_local_memfs.md) · [OpenHands 会话持久化](https://docs.openhands.dev/sdk/guides/convo-persistence) · [OpenHands condenser 源码](https://github.com/OpenHands/software-agent-sdk/blob/main/openhands-sdk/openhands/sdk/context/condenser/llm_summarizing_condenser.py) · [Aider 仓库地图](https://aider.chat/docs/repomap.html) · [Aider 地图源码](https://github.com/Aider-AI/aider/blob/main/aider/repomap.py) · [Aider 历史源码](https://github.com/Aider-AI/aider/blob/main/aider/history.py)

## 版本、许可证和实际复用

- 运行时仍使用 `langgraph==1.2.24` 及 `langgraph-checkpoint-sqlite==3.1.3`，MIT。官方包内的同步 `SqliteStore` 负责精确命名空间内的快照保存和读取。代码未复制或修改，`harness/memory_langgraph.py` 是控制端适配层。默认原生记忆路径不依赖服务器。 [LangGraph 许可证](https://github.com/langchain-ai/langgraph/blob/main/LICENSE) · [官方 SQLite 包](https://pypi.org/project/langgraph-checkpoint-sqlite/3.1.3/)
- `langmem==0.0.30`，MIT，仅隔离兼容性探测，未修改上游源码，未加入部署依赖，也未启动反思任务。探测证据同时记录 `langgraph-checkpoint==4.3.2` 和上述直接参与包的版本。 [LangMem 许可证](https://github.com/langchain-ai/langmem/blob/main/LICENSE) · [固定包元数据](https://pypi.org/project/langmem/0.0.30/)
- Mem0 Open Source、Letta 和 Aider 为 Apache-2.0，OpenHands software-agent-sdk 为 MIT。使用仓库文档与源码作技术比对，未复制、安装或部署这四个项目的代码。 [Mem0 许可证](https://github.com/mem0ai/mem0/blob/main/LICENSE) · [Letta 许可证](https://github.com/letta-ai/letta/blob/main/LICENSE) · [OpenHands SDK 许可证](https://github.com/OpenHands/software-agent-sdk/blob/main/LICENSE) · [Aider 许可证](https://github.com/Aider-AI/aider/blob/main/LICENSE.txt)

## 复现

从仓库根目录执行。示例使用任务的 Windows 虚拟环境。完整证据中提供 `phase7_langmem_probe.py` 和实测 JSON。

```powershell
$env:PYTHONUTF8 = '1'
$env:PYTHON_DOTENV_DISABLED = '1'
..\review-venv\Scripts\python.exe -m pytest -q tests/test_memory_langgraph.py
..\review-venv\Scripts\python.exe -m pip install --target ..\phase7-langmem-isolated langmem==0.0.30 langgraph==1.2.24 langgraph-checkpoint-sqlite==3.1.3 langgraph-checkpoint==4.3.2 langchain==1.5.2 langchain-core==1.8.5 trustcall==0.0.39
$env:PYTHONPATH = (Resolve-Path ..\phase7-langmem-isolated).Path
..\review-venv\Scripts\python.exe ..\phase7_langmem_probe.py
```

Catalog 测试在现有项目环境实测 3 项通过，分别覆盖第二进程持久性、命名空间隔离和有界替换，以及检测内容摘要不一致。该摘要用于发现无意损坏，记录授权与外发边界由上层控制端保护。
