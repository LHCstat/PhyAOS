# PhyAOS 架构

## 命令与模块

`phyaos` 和 `python -m phyaos` 使用同一个 CLI 分发入口。基础包依赖 Python 标准库，运行受版本控制的 Agent 任务时还需要 Git。安装选项、输入示例和报告查看方式见 [README](../README.md)。

| 模块 | 入口与职责 | 主要证据 |
| --- | --- | --- |
| 01 Agent Runtime | `run`、`show`、`retry`，以 Git 提交为输入在独立工作树调用选定后端 | 任务快照、提交、原始回复、状态及重试来源 |
| 02 AutoResearch | `optimize`，用独立评分程序筛选候选，完成搜索后再检查留出集 | 候选源码、数据摘要、时间预算、评分与选取原因 |
| 03 Skill Evolution | `skill capture/propose/evaluate/publish`，从失败提议变更，经冻结用例和审查发布 | 原文和候选哈希、最新评价及审核回执 |
| 04 Memory | `memory record/search/history/resolve/handoff`，以 SQLite 共享版本化条目 | 条目来源、冲突版本、解决原因和交接文件 |
| 14 材料学 Skills | `skills/materials/`，从可引用的说明和独立检查程序处理材料计算场景 | 规则输入、结果和可运行用例 |
| 13 物理规律发现 | `materials-import`、`discover`，审计计算来源、构造周期体系描述符并按超胞族比较模型 | 数据源和哈希、分组、公式、独立留出误差、训练评分和实验建议 |
| 09 论文复现 | `reproduce`、`verify-reproduction`，以注册的数值问题和独立评价器重算论文结果 | 冻结任务、原始计算、对照实验、评价与归档校验 |
| 10 假设竞争 | `arena`，用带不确定度和来源的观测对照可证伪假设 | 正反证据、模型差异和推荐实验 |
| 20 Tool Factory | `tool stage/propose/evaluate/publish/list/call`，通过 JSON Schema 和真实容器验证工具，再经人工审批发布 | 工具版本、内容哈希、独立测试、批准的权限和调用记录 |

## 执行与状态边界

Agent 适配器构建厂商 CLI 参数、输入和原生回复，向 Runtime 返回统一记录。认证和宿主沙箱由实际后端控制。Docker 执行器用于实验程序、评价器和已批准工具，候选代码与评价代码运行在独立进程或容器中。

命令默认在 `.phyaos/runs` 写状态。全局 `--state-dir` 选择外置目录。Agent 工作树绑定输入 Git 提交，实验与评估证据保存在关联产物中。SQLite 记忆按项目隔离，任务记录使用版本化 JSON。[运行记录契约](../schemas/run-v1.schema.json)

发布 wheel 包含 CLI、运行时，以及复现和材料导入使用的 Slurm、Wannier90 检查器。样例、项目级 Schema 和可独立使用的材料学 Skills 随源码 checkout 和源码包提供。

第二轮编排工作复用表里的入口。进入后续阶段时，在 [开发记录](../PROJECT_STATE.md) 更新公开接口、版本迁移、调用权限和独立验收记录。
