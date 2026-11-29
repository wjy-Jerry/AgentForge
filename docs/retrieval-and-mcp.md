# MCP 项目资料与代码检索对照实验

## MCP 接入

`harness/mcp_tools.py` 在自适应真实模型运行的计划阶段读取一次可选项目资料。该能力使用本地 stdio 上的 MCP Python SDK，由部署者选择并信任服务器。程序发现并调用固定的 `project_notes`，附加到计划输入。服务器必须声明只读和闭域，参数固定为空对象。服务进程获得 SDK 的默认环境白名单，并从临时空目录启动。宿主操作系统和当前账户决定服务器实际权限。模型只收到最多 4,000 字符的文本资料，计划提示词将资料视为数据。事件记录工具名、耗时、长度和错误类型。 [MCP stdio 规范](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports#stdio) · [MCP 工具规范](https://modelcontextprotocol.io/specification/2025-11-25/server/tools) · [MCP Python SDK 客户端传输](https://py.sdk.modelcontextprotocol.io/client/transports/#stdio)

从项目虚拟环境运行 `python -m pip install -r requirements-mcp.txt`。在自选目录保存以下 JSON，将三个路径替换为绝对路径。本地助教示例提供了可复现服务器 `scripts/harness_mcp_notes.py`，它读取启动参数选择的 UTF-8 文本。将 `HARNESS_MCP_PROJECT_NOTES` 指向这个 JSON 文件，启动 Worker 后运行 `engine=adaptive` 与真实模型模式。

```json
{
  "command": "C:/absolute/path/to/.venv/Scripts/python.exe",
  "args": ["-I", "C:/absolute/path/to/scripts/harness_mcp_notes.py", "C:/absolute/path/to/project-notes.md"],
  "timeout_seconds": 5
}
```

项目资料适合补充团队的只读接口约定、业务术语及制定计划所需的先验条件。生产权限、修改工件、任意命令及网络访问仍由原执行路径管理。SDK 通信超时后清理子进程，退出耗时可能受操作系统影响。未配置时模块静默关闭，已配置但无法读取时留下失败事件并继续规划。离线 fixture 和四引擎公平对比禁用这项额外输入。

普通本地文件也能满足单机演示需求。保留 MCP 是为了验证真实协议、超时、数据边界和能力发现，并让工具定义与外部资料提供者独立部署。HTTP、通用代理工具列表和带副作用工具会扩大权限边界，当前用例只需单个本地只读能力。

## 代码检索实验

两个检索器共同使用固定提交 `20afc60cd6917e35e672b834bec0a7f8eb09a68d` 的 Git 跟踪源码。新建独立 SQLite 索引，避免跨提交的文档统计共享。生产 `CodeKnowledge.search` 提供 FTS5/BM25。实验方法使用相同代码块的路径、符号和内容，做 TF-IDF 与截断 SVD，再用向量余弦排序。NumPy LSA 是无网络语料内的潜在语义基线，能够检验词项共现，适用范围由本仓库语料决定。该实验使用已有 NumPy，未新增独立向量存储。 [SQLite FTS5](https://www.sqlite.org/fts5.html#the_bm25_function) · [截断 SVD 与 LSA](https://scikit-learn.org/stable/modules/generated/sklearn.decomposition.TruncatedSVD.html)

```powershell
$env:OPENBLAS_NUM_THREADS = '1'
python -m harness.retrieval_eval --output runtime/retrieval-comparison.json
```

评测对排名中的重复文件去重，以文件为判定单位，保留命中代码块的行号和 Git 内容哈希。16 条手工标注探针分成标识符和行为描述两类，每条交替计时 7 次。结果适用于这组公开探针和给定提交，真实模型能力、保留任务成功率与语义向量 provider 需要单独验证。

实测环境为 Windows 11、Python 3.13.1、SQLite 3.45.3、NumPy 2.5.5。索引包含 57 个文件、533 个代码块，LSA 保留 48 维。7.097 秒包含 Git 快照和 FTS5 建索引，LSA 在现成代码块上额外构建 224.047 ms。

| 查询组 | 检索器 | Recall@5 | MRR@5 | 查询中位耗时 |
| --- | --- | ---: | ---: | ---: |
| 全部 16 条 | FTS5/BM25 | 0.750 | 0.6302 | 9.746 ms |
| 全部 16 条 | NumPy LSA | 0.750 | 0.4219 | 0.233 ms |
| 8 条标识符 | FTS5/BM25 | 1.000 | 1.0000 | 6.610 ms |
| 8 条标识符 | NumPy LSA | 1.000 | 0.5625 | 0.230 ms |
| 8 条行为描述 | FTS5/BM25 | 0.500 | 0.2604 | 12.235 ms |
| 8 条行为描述 | NumPy LSA | 0.500 | 0.2813 | 0.256 ms |

两者在行为类各找回 4 个目标文件，且命中有互补。LSA 找到包含打包逻辑的文件，FTS5 找到独立验收逻辑。整体 FTS5 排名更靠前，继续作为默认。延迟比较记录实际代码路径，FTS5 每次重新打开磁盘索引及取回候选，LSA 使用已经加载的矩阵。后续可用持久 SQLite 连接做公平的存储层延迟对照，并在更大保留题集上验证混合排序。
