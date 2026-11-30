# PhyAOS 开发记录

恢复开发时先读本文件，再读当前模块的代码和测试。每次改动更新这里的实现、决策、验证与下一步。只在仓库中保存可公开的技术信息，运行参数、原始任务和模型输出保存在本地运行目录。

## 范围与顺序

- 已确认的主路线依次是 01 统一 Agent 调度 → 02 通用 AutoResearch → 03 自进化 Skills → 04 持久化记忆 → 14 计算材料学技能库 → 13 自动发现物理规律 → 09 AI 科学家 → 10 假设竞争 → 20 工具工厂。
- 05 个人 Agent 基准平台、15 HPC 执行引擎、17 科研错误审计、16 材料构型主动搜索、08 百 Agent 集群已移出范围。07 跨 Agent 执行轨迹与回放暂缓。模块功能测试和单次运行诊断仍用于验收。
- 06、11、12、18、19 在原文的项目清单中，原文的开发顺序没有为它们排期。先沿已有路线推进。
- 仓库是 `LHCstat/PhyAOS`，初检无提交。开发分支为 `feat/01-agent-runtime`。真实账户兼容性与离线测试分别记录。

## 01 统一 Agent 调度

首个可运行版本已通过 Windows 验证。Python CLI 支持 run、show 和 retry，供下一步 AutoResearch 调用。入口在 phyaos/__main__.py。

- 输入为 UTF-8 Markdown。后端、权限、超时由操作者提供。运行时固定 Git 基线，记录版本化任务、结果和必要诊断。任务内容通过标准输入交给 Agent。
- 选择直接调用厂商 CLI，先把运行器和输入输出约定跑通。ACP 提供会话、文件工具与权限协商，未来可作为另一种适配器；首阶段无需承担其双向会话生命周期。
- 每次运行从已提交的 Git 版本创建 detached worktree。原文件改动保留在原 checkout，执行产物保留在本次 worktree。运行器清除工作区相关的 Git 环境覆盖并禁用 replace refs，确保记录的哈希对应实际内容。Git worktree 共享对象库和 refs，访问权限由后端和宿主负责。
- 默认只读，`workspace-write` 必须显式启用。统一预算采用运行时限；Claude 有额外回合限制，平台费用由账号处理。
- `retry` 从原任务和原 Git 版本创建独立的新尝试，保留来源 ID。先实现可重试执行，后端会话和模型中间状态属于更深的恢复能力。
- 任务与结果契约见 schemas/run-v1.schema.json。运行文件按 ID 保存，结果使用原子替换。提供商原始输出保存在本次本地运行目录，跨后端回放等 07 功能暂缓。
- Windows 的长任务写入满管道会挡住超时，由独立线程负责写入。后端退出可能遗留子进程，Windows 启动前使用 Job Object，POSIX 清理同一进程组。程序查找逐个检查 PATH 上的绝对目录。模型输出中的非有限数字会被拒绝，保证状态文件为有效 JSON。

### 技术资料

- 本机 `codex exec --help` 核对了 stdin、JSONL 和沙箱。Claude Code 官方 CLI 文档及本机帮助核对了非交互 JSON、`--restricted` 和权限模式。[Codex CLI](https://developers.openai.com/codex/cli/reference/) · [Claude Code CLI](https://code.claude.com/docs/en/cli-reference)
- Antigravity 官方文档给出流式标准输入、终止事件和权限模式。用官方发布清单的 SHA-512 核验 Windows CLI，将二进制留在本地忽略目录，只在验证进程的 PATH 中启用。[Antigravity headless](https://antigravity.google/docs/cli/headless/) · [Antigravity CLI](https://antigravity.google/docs/cli/reference/) · [Windows Job Objects](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects)

### 验证记录（2026-11-30）

- Windows、Python 3.13 和 Git 2.45.1 下，python -m unittest discover -s tests -v 通过 12 项。涵盖原生输出解析、严格 JSON、真实 Git 隔离、失败重试、Git replace refs、Windows 超时及后台进程回收。
- 三个真实登录后端均运行同一份 examples/smoke.md。Codex CLI 0.166.0、Claude Code 2.1.314、Antigravity CLI 1.5.20 均以 0 退出，统一结果为 succeeded，去掉结尾换行后均返回 PHY-AOS-OK。原始记录留在本地 .phyaos/auth-smoke/。
- 真实实跑采用临时 Git checkout 和只读模式。三家后端的真实写入权限和 POSIX 信号路径待环境验证。预算当前为墙钟超时，Claude 另外设有回合数上限。
- 独立代码审查复现了 Windows PATH 优先级、Git 内容替换、后台进程和非标准 JSON 问题，相关回归用例均已通过。

## 02 通用 AutoResearch

下一步为单实验的最小闭环。原 AutoResearch 允许改动 train.py，在 prepare.py 中固定训练预算和评分逻辑，通过 Git 接受好结果或回退。PhyAOS 沿用固定评价和预算约束，将独立评分从具体模型程序中抽出。[原项目实验流程](https://github.com/karpathy/autoresearch/blob/master/program.md) · [原项目评分与数据代码](https://github.com/karpathy/autoresearch/blob/master/prepare.py)

- 先验证基线、候选改动、独立评分、接受或回退、留出集复核五个步骤。只将候选源码带入后续实验版本，评价程序与数据在候选仓库之外。
- 首个验证用 CPU 可复现示例。记录每次尝试、基线提交、评分、采用状态和最终选中源码。
- 本地直接运行用于可信候选和可信执行环境。隔离运行器、多目标和并行搜索按后续实际场景扩充。
