# Phase 6 的公开仓库任务

任务基于 [more-itertools v10.8.0](https://github.com/more-itertools/more-itertools/tree/v10.8.0) 的 MIT 许可源码。
固定提交为 `8c1a6ef241b51ff055e89219f050ccf4f15f37f6`。这批任务为项目自建，包含 Phase 5 的单文件修复和跨文件 API 扩展，以及 Phase 6 新增的跨模块保留任务。

- `feedback/` 由仓库工作流使用。测试源码仅挂载到执行容器，修复流程只能根据结果反馈。
- `holdout/` 由实验控制端在候选冻结后单独运行。测试源码和结果均不进入模型调用或修复反馈。
- Registry 为任务、需求及两组测试记录哈希。实验输出保留固定提交、阶段和真实运行模式。

仓库克隆命令如下。运行实验前确认提交并保持原始工作树干净。

```sh
git clone --depth 1 --branch v10.8.0 https://github.com/more-itertools/more-itertools.git more-itertools
git -C more-itertools rev-parse HEAD
```
