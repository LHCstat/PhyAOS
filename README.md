# PhyAOS

PhyAOS 是面向计算物理工作流的 Agent 框架。模块 01 提供统一的 Markdown 任务入口、Git worktree 隔离、超时和可重试的本地执行结果。

## 快速开始

需要 Python 3.11+、Git，以及 PATH 上已完成登录的后端 CLI。Codex 和 Claude Code 使用各自的本地认证，Antigravity 对应命令为 agy。CLI 仅调用操作者选择的后端。

从本仓库根目录执行以下命令。--repo 指向有至少一个提交的 Git checkout。

~~~sh
python -m phyaos run examples/smoke.md --backend codex --repo .
python -m phyaos run examples/smoke.md --backend claude --repo .
python -m phyaos run examples/smoke.md --backend antigravity --repo .
~~~

运行前可用 python -m pip install . 安装命令 phyaos。

## 运行和恢复

- 默认权限为 read-only。可用 --permission workspace-write 允许后端修改本次 worktree。Codex 使用 CLI 工作区沙箱，Claude Code 使用 --restricted 并限制可用工具，Antigravity 采用 plan 或 accept-edits 模式及厂商支持的终端沙箱。后端行为仍取决于各自配置和宿主环境。只对可信仓库和任务使用本工具。
- --timeout 以秒为单位限制后端墙钟时间，默认 120。Git 命令有独立超时，进程清理可能额外耗时。费用、额度和网络权限由后端及宿主管理。
- 每次运行以已提交的 Git 版本为起点。任务文档可来自任意位置，Agent 能看到的仓库内容以该提交为准。运行结果、后端标准输出和诊断，以及 worktree 均保存在 .phyaos/runs/<run_id>/。可在子命令前通过 --state-dir 指定其他本地位置。
- run 返回一个 JSON 对象。状态 succeeded 表示后端完成并返回可解析的回复，任务本身的正确性由调用者核对。退出码 0、2、3、4、124、130 分别表示成功、输入或前置条件错误、后端缺失、执行失败、超时和中断。
- 用 python -m phyaos show <run_id> 查看历史结果。用 python -m phyaos retry <run_id> 从同一提交重新执行已保存的任务。若进程意外退出并留下 running 记录，确认停止后加 --allow-incomplete。
- 执行目录不会自动删除。需要回收时先检查并保存改动，再对对应路径执行 git worktree remove <worktree>。运行目录可能包含科研任务和模型输出，应留在本地。

后端版本与兼容性、架构选择、已知限制和后续开发进度见 [PROJECT_STATE.md](PROJECT_STATE.md)。持久化记录契约见 [run-v1.schema.json](schemas/run-v1.schema.json)。

## 验证

~~~sh
python -m unittest discover -s tests -v
~~~

测试使用临时 Git 仓库和本地子进程，无需 API 密钥。
