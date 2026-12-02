# 科研工作流

工作流使用冻结的有向无环图调度。Markdown 可包含显式 JSON 计划，也可用一行中英文指令复现并校验 FHS 2005。任务说明与计划共同存档。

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

| 动作 | `inputs` |
| --- | --- |
| `reproduce` | `study`，当前注册 `fhs-2005` |
| `verify-reproduction` | `directory`，由本工作流产生的复现归档 |
| `discover` | `dataset`，内嵌或由依赖提供的物理发现数据对象 |
| `arena` | `specification`，内嵌或由依赖提供的假设竞争对象 |
| `assert-equal` | `actual` 与 `expected`，可为 JSON 值 |

每步可设 `timeout`、`attempts` 和 `approval`。总墙钟从第一次执行开始，包含后续等待审批的时间，单步受到剩余总时间约束。当前动作均可离线执行。工作流以每次尝试的专用目录调用原 CLI，记录输入、标准输出、错误与哈希。

仓库的 `.phyaos/runs/research` 默认保存计划、状态、Markdown 报告和执行产物。控制进程中途退出时，未持久化结果的步骤标为中断。确认原尝试已停止后，可用 `--retry-interrupted STEP` 使用剩余尝试次数。失败、跳过或中断的前置步骤会限制依赖步骤执行。保留各次尝试便于检查失败及恢复原因。
