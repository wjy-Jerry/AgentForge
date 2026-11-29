# 扩展任务集与复现实验

本套件有 20 个可执行任务。16 个生成任务向四种架构提供同一份规格，4 个受控任务向现有线性、固定图和自适应图提供同一份故障注入。单轮产生 76 行记录。受控组中的原始引擎不具备同等注入接口，清单显式标记不适用。

| 任务范围 | 部署行为或事件 |
| --- | --- |
| 记录基本工作流 | 创建读取、删除语义、输入验证、Unicode 与 CSV 边界 |
| 记录状态与新增行为 | 重启持久化、条件查询、更新保留标识、规范化后的重复项 |
| 园区工作流 | 最后一个名额、禁用园区、历史日期和远期日期、跨园区重复校验 |
| 园区状态 | 支付幂等、取消后释放名额、配置重启恢复、未知园区 |
| 受控工作流 | 依赖拓扑与验证、多文件修订、一次工具读取失败、明确的版本化需求覆盖 |

五个任务属于公开冻结保留组。规格进入生成工作流，带具体输入的 HTTP 探针在应用隔离副本内执行。断言、预期响应和评分逻辑保留在外部宿主上。修复工具会看到真实的公共诊断。外部断言从未参与规划、修复、MCP 或项目知识检索。公开保留组可以复现，任何能读取仓库的人都能查看内容。修改任务规格或断言时需要更新套件摘要并重新评测。

本轮开发烟测提前运行了 `vehicles-release-on-cancel` 和 `repair-versioned-requirement`，因此保留标签的 5 项中有 2 项事前已暴露。`records-unicode-multiline`、`records-update-in-place` 和 `vehicles-date-window` 的完整外部评测没有参与开发烟测，三项另行统计。保留组公开可见，未采用盲测。

四个受控任务使用脚本模型模拟同一组写入与修复决策。自适应图在同一 `code` 依赖之后可以并行执行两种只读审阅，测试等待两路审阅。读取不存在文件的故障只在真正运行读取工具的自适应路径触发。版本化需求的 r1 和 r2 在规格中明确写明，评测验证采用 r2 的能力。受控修复结果只说明执行机制能处理这些预定条件。

## 离线执行

```sh
python -m evaluation.expanded --output .artifacts/expanded-fixture --repeats 1 --seed 7
python -m evaluation.expanded --output .artifacts/expanded-holdout --suite generation --split holdout
python -m evaluation.expanded --output .artifacts/expanded-repair --suite controlled
```

支持 `--case` 重复筛选任务与 `--engines` 筛选引擎。使用全新输出目录。生成组使用各引擎原有的离线 fixture 策略，因此也测出了原始和加固基线模板支持范围的差异。受控组仅使用脚本模型，所有离线记录的模型用量和成本未知。耗时包含引擎运行与评测，旧版本由独立进程启动，测得的是端到端运行开销。

本轮原始结果为生成组原始线性 0/16、加固版 13/16、固定图 12/16、自适应图 13/16，受控组当前线性 3/4、固定图 4/4、自适应图 4/4。原始记录的两个异常墙钟超时仍计入分母。单独复跑固定图的 Unicode 记录和当前线性的版本化需求均通过，分别为 6.556 秒和 14.915 秒。耗时和成功率不应用来外推真实提供方行为。

## 真实模型执行

准备 Docker runner、`OPENAI_API_KEY`、`DESIGN_MODEL`、`CODE_MODEL`、`TEST_MODEL`。如果使用兼容提供方，设置 `OPENAI_BASE_URL`。按部署说明准备工作环境。真实模式只执行原生生成组。

```sh
python -m evaluation.expanded --output .artifacts/expanded-model --mode model --suite generation --repeats 3 --seed 7
```

统一密钥、模型标识、Docker image、评测探针和主预算。额外 MCP 通路须显式关闭，可取消 `HARNESS_MCP_PROJECT_NOTES` 的配置。故障修复策略属于架构的一部分。固定图和历史加固原有整组再生成策略与自适应图的局部修补次数不同，测量结果会包含这些策略差异。Token 来自提供方，未知值保留为空。配置版本化报价后汇总已完整计量的估计成本，缺测保留空值。

## 证据产物

- `manifest.json` 记录架构提交、是否有工作区修改、任务摘要、Python 与依赖版本、预算、日期锚点、工具策略、组别与适用性。
- `runs.jsonl` 记录每次尝试的独立验收、公共验收、状态、修复轮数、工具次数、失败原因、延迟和模型用量。
- `runs/*/events.json` 记录运行中的实际事件，定位依赖顺序、补丁、失败恢复与并行审阅。
- `summary.json` 按组别、开发集、保留集提供分母和分布。样本量较小时不以点估计宣称速度优劣。
