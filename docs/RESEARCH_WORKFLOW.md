# 科研工作流

工作流使用冻结的有向无环图调度。Markdown 可包含显式 JSON 计划，也可用一行中英文指令复现并校验 FHS 2005。任务说明与计划共同存档。一般目标可交给操作者选择的规划器，采用请求摘要与计划摘要完成交接。 [外部科研规划交接](RESEARCH_PLANNING.md)

## FHS 2005 自然语言任务

在 Markdown 文件中写 `复现并验证 FHS 2005。` 或 `Reproduce and verify FHS 2005.`，再运行示例。

```sh
python -m pip install -e ".[research]"
python -m phyaos research examples/research/fhs-goal.md
```

规划器将这类任务冻结为 `reproduce` 和 `verify-reproduction` 两个步骤。校验步骤接收复现步骤输出的归档目录。其他目标、多行任务以及自定义参数使用一个 `phyaos-plan` JSON 围栏。已有围栏的任务按其中的显式计划执行。

## 带审批的显式计划

```sh
python -m pip install -e ".[research]"
python -m phyaos research examples/research/fhs.md
python -m phyaos research examples/research/fhs.md --approve review LOCAL_REVIEWER
```

第一次执行数值复现和独立归档校验，并在 `review` 步暂停，退出码 `5` 表示等待审批。在 `report.md` 中检查状态和产物链接后，以实际审核者名字执行第二条命令。对同一份规范化计划再次调用，会读取同一个工作流日志并跳过已成功步骤。重新运行已验收实验时，创建一份描述新任务或新参数的计划。

## 计划与动作

围栏标记为 `phyaos-plan`。计划包含 `schema_version`、`project` 和 `steps`，可给出 `parallelism` 和 `max_seconds`。动作通过 `after` 指定依赖。使用 `{"$step":"id","field":"name"}` 引用直接依赖的输出。`when` 可以用 `step`、`field` 和 `equals` 对已完成的依赖输出作条件判定。

围栏内的 JSON 浮点字面量须保持原有十进制数值。例如，`125e-3` 与 `0.125` 等价，`1e-400` 会因解析后变成零而被拒绝。

| 动作 | `inputs` |
| --- | --- |
| `reproduce` | `study`，当前注册 `fhs-2005` |
| `verify-reproduction` | `directory`，由本工作流产生的复现归档 |
| `discover` | `dataset`，内嵌或由依赖提供的物理发现数据对象 |
| `arena` | `specification`，内嵌或由依赖提供的假设竞争对象 |
| `assert-equal` | `actual` 与 `expected`，可为 JSON 值 |
| `backend-route` | `allowed` 后端列表、`required` 能力列表与 `permission`，输出候选顺序 |
| `agent-run` | `prompt`、`required` 能力列表与 `backend`。`null` 选择符合许可的首个后端 |
| `memory-recall` | 同一工作流的 `project`，以及字符串或 `null` 的 `query` |
| `memory-capture` | `candidates`，内嵌候选对象、候选数组或直接依赖的单一输出字段，需要步骤审批 |
| `skill-capture` | `name` 与内联失败证据 `evidence`，保存至本次尝试 |
| `runtime-show` | 本地共享状态中的 `run_id` |
| `tool-call` | 已发布的工具 `name`、固定 `version` 和 JSON `input`，需要本地 Docker |
| `tool-discover` | 科研任务 `task`、JSON `input`、允许调用的版本对 `allowed` |
| `tool-invoke` | 同一 `task`、`input` 和 `allowed`，以及匹配结果的 `selected`，需要步骤审批及本地 Docker |
| `materials-check` | `checker` 取 `slurm-observations` 或 `wannier90-hr`，`input` 分别为已有的记账观测或哈密顿量文本 |
| `autoresearch-score` | 冻结的 Python `source`、独立 `scorer`、含 `inputs` 与 `targets` 的 `cases`、`split` 及本地 Docker `image_id` |

每步可设 `timeout`、`attempts` 和 `approval`。总墙钟从第一次执行开始，包含后续等待审批的时间，单步受到剩余总时间约束。工作流复用现有 CLI 和 Tool Factory 接口，在各次尝试记录输入、标准输出、错误与哈希。后端路由只计算候选，Agent 执行通过单独的 `agent-run` 动作启用。

仓库的 `.phyaos/runs/research` 默认保存计划、状态、Markdown 报告和执行产物。控制进程中途退出时，未持久化结果的步骤标为中断。确认原尝试已停止后，可用 `--retry-interrupted STEP` 使用剩余尝试次数。失败、跳过或中断的前置步骤会限制依赖步骤执行。保留各次尝试便于检查失败及恢复原因。

新任务从同一项目检索有来源的记忆，并保存检索快照。工作流完成后会把步骤结果摘要登记到项目记忆。审批和恢复会先核对计划、尝试文件与复现归档。 [共享记忆服务](MEMORY_SERVICE.md) · [后端能力](BACKEND_CAPABILITIES.md)

材料检查的科学判定在 Wannier90 的 `output.status` 或 Slurm 的 `output.latest.status`。可在后续步骤按判定决定是否继续。`autoresearch-score` 要求步骤审批。候选和评分器在两个独立 Docker 容器中执行，候选只接收 `cases.inputs`，评分器接收完整用例。

## 发现并调用已发布的工具

`allowed` 使用 `[工具名, 版本号]` 对的 JSON 数组。`tool-discover` 从共享状态目录的本地注册表返回 `matched`、`ambiguous` 或 `no_match`。仅 `matched` 提供非空的 `selected`。下面的计划在发现步骤没有唯一匹配时跳过调用。

```phyaos-plan
{
  "schema_version": 1,
  "project": "coordination",
  "steps": [
    {
      "id": "search",
      "action": "tool-discover",
      "inputs": {
        "task": "periodic coordination",
        "input": {"cell_lengths": [5, 5, 5], "positions": [[0, 0, 0], [4.8, 0, 0]], "cutoff": 0.5},
        "allowed": [["periodic-coordination", 1]]
      }
    },
    {
      "id": "compute",
      "action": "tool-invoke",
      "after": ["search"],
      "when": {"step": "search", "field": "status", "equals": "matched"},
      "approval": true,
      "inputs": {
        "task": "periodic coordination",
        "input": {"cell_lengths": [5, 5, 5], "positions": [[0, 0, 0], [4.8, 0, 0]], "cutoff": 0.5},
        "allowed": [["periodic-coordination", 1]],
        "selected": {"$step": "search", "field": "selected"}
      }
    }
  ]
}
```

已发布对应版本后使用 `phyaos research tools.md` 启动计划，检查发现记录，再用 `phyaos research tools.md --approve compute REVIEWER` 审批。执行前会用给定任务、输入和允许名单重新匹配，唯一匹配须与保存的选择一致。执行器还会复核该版本的登记摘要和审批证据，在已批准的隔离 Docker 镜像中运行，并在尝试目录内归档输入与日志。 [科研工具工厂](../README.md#科研工具工厂)

## 有调用额度的只读 Agent 步骤

`agent-run` 步骤须有 `approval: true`。首次运行和后续恢复需提供同一份许可，通过 `--agent-repo` 指定明确可对所选后端开放的本地仓库，通过 `--agent-commit` 指定完整提交 ID。每项 `--agent-backend` 按偏好顺序列出允许的后端，`--max-agent-invocations` 指定整个工作流的调用上限。查看报告链接的已解析审批请求后，使用 `--approve STEP REVIEWER`。允许有条件的适配器能力时使用 `--allow-conditional-agents`。仅在明确允许对外提供已归档项目上下文时加 `--include-agent-memory`。

每次尝试在执行前持久化占用一个调用额度。`backend: null` 的审批请求列出符合条件的后端顺序。确认失败后的下一次尝试按该顺序选择，固定后端的步骤始终使用指定后端。输出不确定时保留额度，需确认原进程停止后才可显式重试。调用数由工作流限制，实际计费由提供商账户约束。状态目录包含解析后的提示、结果与证据，由操作者控制访问。

## 审批并保存项目记忆

`memory-capture` 接受一条结构化候选或最多 64 条的数组。字段为 `kind`、`key`、`content` 和可选的带时区 `expires_at`。在现有文本清理后，键和正文分别限 160 和 3000 字符。可以直接使用上游 Agent 的 `response`，其中只能包含候选对象或数组的 JSON 文本。单条候选在审批预览中显示为一项数组，来源仍绑定原始归档。系统限制 JSON 文本和审批请求各不超过 1 MiB，拒绝重复 JSON 键、非法候选字段及不合法的文本，任一候选不合格时整批失败。候选不能提供项目、来源或核验状态。 [记忆类型与时效](MEMORY_SERVICE.md#结构化候选)

下面的步骤可接在已有 `origin-agent` 动作之后。`response` 只需提供候选字段。对 Agent 来源，预览与审批都会核对实际归档字节及步骤输出摘要。归档缺失或两者不符时，审批与写入均被拒绝。

```json
{
  "id": "capture",
  "action": "memory-capture",
  "after": ["origin-agent"],
  "approval": true,
  "inputs": {"candidates": {"$step": "origin-agent", "field": "response"}}
}
```

审批前从运行报告打开 `memory-approvals/step-capture.json`，检查解析后的全部候选及其来源，再用 `--approve capture REVIEWER` 继续。审批记录绑定冻结项目、运行、步骤和确定的输入来源。内嵌候选绑定计划摘要，上游候选绑定直接依赖输出的摘要，Agent 结果同时绑定本地归档摘要。恢复时复核该记录，重复尝试沿用同一记忆来源。捕获结果返回受影响条目 ID、各自的新建及重复条目数和审批请求摘要。

这项审批允许将候选作为观察写入项目记忆。事实候选仍需另行核验。新记忆可通过后续工作流显式检索。每个已启动工作流继续使用初次冻结的记忆上下文，对外提供该上下文仍须单独授权。
