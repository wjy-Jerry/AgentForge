# AgentForge

AgentForge 为受控 Python 仓库任务提供原生和 LangGraph 调度、工具权限、持久预算、补丁审批和独立验证。通用 SDK 支持本地安装和离线 Demo。

从源码目录运行 python -m pip install .。在同一 Python 环境运行 agentforge-sdk --state /tmp/agentforge-demo 7 13 -2，期望返回 18。该演示使用确定性响应，不消耗模型额度。仓库工作流另需 requirements.txt 和本地 Docker。

候选版包含可恢复的 SWE-bench Lite 分组运行器、独立评分结果分析、MCP traceparent 转发及模型路由保护。正式 Python 仓库工作流需操作员提供固定 Git 版本和写范围。准备正式公开发行前，需要确认 AgentForge 源码分发许可证和原始贡献者的授权范围。参见[最终候选版安装、追踪验证和发布说明](docs/final-validation.md)。

[英文说明](README.md) · [工程交付指南](docs/effectiveness-delivery.md)
