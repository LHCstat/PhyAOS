# PhyAOS 后端能力与离线诊断

```sh
python -m phyaos backend list
python -m phyaos backend show claude
python -m phyaos backend doctor antigravity
python -m phyaos backend candidates --require structured_output --allow claude --allow codex
```

`list` 和 `show` 返回版本化 JSON。每项能力包含当前适配器的支持状态、适用的运行权限、限制和证据。`doctor` 使用 Runtime 的绝对 `PATH` 查找规则，满足查找条件时报告 `found`。该命令启动进程数为零，版本字段为 `null`，认证字段为 `not_checked`。所有指定的可执行文件均找到时退出码为 0，存在缺失时为 3。省略后端名称会检查全部适配器。

## 在编排中筛选后端

```python
from phyaos.backend_capabilities import backend_candidates

choices = backend_candidates(
    ("structured_output",), allowed=("claude", "codex"), permission="read-only"
)
```

筛选保留调用方的后端顺序，并要求候选支持指定权限及各项能力。`supported` 表示适配器或 PhyAOS Runtime 已接入该路径。`conditional` 表示还需要宿主条件或独立执行器。`unsupported` 表示这项能力超出当前适配器接口。使用 `allow_conditional=True` 或 `--allow-conditional` 可筛选带条件的候选，由调用方在使用前核对条件。结果是静态候选顺序。认证、设备就绪、沙箱实际生效与账户额度仍是调用前的独立条件。

默认的 `allowed=None` 或省略 `--allow` 会遍历适配器注册表，便于查看静态候选。执行授权由调用方单独确定。编排器应显式传入操作者批准的后端列表。`allow_conditional` 接受布尔值。

| 能力 | 适配器接口的范围 |
| --- | --- |
| `read_only`、`workspace_write`、`permission_control` | 记录每种权限和后端实际使用的模式。Antigravity 的隔离依赖宿主支持。 |
| `structured_output` | 解析提供商原生 JSON 事件到 `AgentReply`。应用按自己的输出数据契约进一步校验。 |
| `code_execution` | Codex 与 Antigravity 依赖宿主命令权限。当前 Claude 模式只开放文件工具。 |
| `timeout_cleanup` | Runtime 提供时限、Windows Job Object 或 POSIX 进程组清理。 |
| `autoresearch`、`tool_generation` | 提供商生成源码。PhyAOS 负责独立评价，工具还需要 Docker 与人工审批。 |
| `scientific_workflow` | 支持按工作流请求只读提案或复核。运行证据和科研验收随工作流记录。 |
| `automatic_memory_handoff`、`tool_call`、`failure_resume` | 当前使用 PhyAOS 的手动记忆导出、Docker 工具调用与原提交新尝试。自动交接及会话级故障接续需要编排支持。 |

## 证据范围

`historical_live` 来自开发记录中指定的真实历史场景。只读和原生 JSON 证据对应当次 Windows 实跑的 Codex CLI 0.166.0、Claude Code 2.1.314 与 Antigravity CLI 1.5.20。记录中的空版本或平台字段表示该场景的版本或平台未确定。`offline_fixture` 来自测试中的本地替身或 Runtime 执行路径。`partial`、`timed_out`、`authentication_blocked` 保留了原先的结果。第二轮真实兼容性验收仍需授权及实际环境，并应记录每个场景的版本、权限、退出结果和证据。 [开发记录](../PROJECT_STATE.md)

适配器约束参考各提供商的 CLI 文档。 [Codex CLI](https://learn.chatgpt.com/docs/developer-commands?surface=cli) · [Claude Code CLI](https://code.claude.com/docs/en/cli-reference) · [Antigravity CLI](https://antigravity.google/docs/cli/reference/) · [Antigravity 无界面模式](https://antigravity.google/docs/cli/headless/)
