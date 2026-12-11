# AgentForge

AgentForge 为受控 Python 仓库任务提供原生和 LangGraph 调度、工具权限、持久预算、补丁审批和独立验证。通用 SDK 支持本地安装和离线 Demo。

从源码目录运行 python -m pip install .。在同一 Python 环境运行 agentforge-sdk --state /tmp/agentforge-demo 7 13 -2，期望返回 18。该演示使用确定性响应，不消耗模型额度。仓库工作流另需 requirements.txt 和本地 Docker。

候选版包含可恢复的 SWE-bench Lite 分组运行器、独立评分结果分析、MCP traceparent 转发及模型路由保护。正式 Python 仓库工作流需操作员提供固定 Git 版本和写范围。准备正式公开发行前，需要确认 AgentForge 源码分发许可证和原始贡献者的授权范围。参见[最终候选版安装、追踪验证和发布说明](docs/final-validation.md)。

[英文说明](README.md) · [工程交付指南](docs/effectiveness-delivery.md)

## 深度迭代

本地候选分支记录了真实 SWE-bench Lite 开发任务的失败链，并改进了规划协议、候选内部错误的修复分流、写动作恢复和评分分类。Docker runner 可以在操作员配置中显式要求 `runc` 或 `runsc`，并在指定 runtime 缺失时停止。Docker 配置提供受限执行，容器仍依赖宿主内核与守护进程的信任边界。

[架构与复跑入口](docs/deep-harness.md) · [开发评测历史](docs/flagship/Model-Compatibility.md)

[真实任务评测协议](docs/real-task-pilot.md)记录 Verified 留出集、两套数据共用的独立评分，以及 mini-SWE-agent 对照的运行方式。
