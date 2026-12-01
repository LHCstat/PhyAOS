# PhyAOS 版本变更

## 未发布 · 0.2.0 开发中

- 从第一轮第四阶段建立统一开发分支 `main`。
- 统一 Python 包及 CLI 版本，新增 `[all]` 和 `[dev]` 安装选项。
- 增加无需 Agent 账户的快速入门、架构和发布文档。
- 建立 Windows、Linux 与多个 Python 版本的 CI，覆盖离线、真实 Docker、覆盖率、静态检查及仓库外安装。
- 增加本地材料数据导入、VASP 来源与收敛审计。发现模块增加周期结构泄漏检查、几何阶段、物理基线和独立留出对照。

## 0.1.0 开发基线

- 模块包括统一 Agent 执行、AutoResearch、Skill Evolution、项目记忆、材料学 Skills、物理规律发现、论文复现、假设竞争与 Tool Factory。
- 数值复现验证 FHS 2005 的两种网格。物理发现的稀疏拟合和 PySR 验证使用合成氧空位体系。
- 可追溯快照为 `phase/04-autonomy@3714ea5`。阶段验收、运行环境和已知限制见 [开发记录](PROJECT_STATE.md)。
