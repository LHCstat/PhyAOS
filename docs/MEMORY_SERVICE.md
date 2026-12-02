# 共享记忆服务

工作流和不同 Agent 可以使用同一个 `--state-dir` 下的 `memory.sqlite3`。数据按项目隔离。已有数据库在首次打开时迁移，保留已有条目、来源、冲突和历史。核心服务使用 Python 标准库。

## 运行入口

```sh
python -m phyaos memory recall study-a --query "离子收敛" --max-chars 4000
python -m phyaos memory recall study-a --query "离子收敛" --format json
python -m phyaos memory ingest-run study-a RUN_ID memory-candidates.json
python -m phyaos memory inspect study-a fact convergence-limit
python -m phyaos memory resolve study-a ENTRY_ID --reason "Checked the final output"
python -m phyaos memory verify-fact study-a ENTRY_ID --reviewer researcher --source final-report.md --reason "Checked VASP stopping evidence"
```

`recall` 按查询词和项目状态确定排序，支持中文短语。`--limit` 限制命中的记忆槽位数。存在争议的同槽当前版本作为一组保留。正文超过预算时，输出能完整保留的来源与状态，并标出被省略的正文。过期版本仍可在 `inspect` 中查看。`--as-of` 可固定过期判定时间，当前选择和归档状态取自同一个数据库快照。

## 结构化候选

运行结束后的候选来自显式 JSON。来源是调用者提供的定位符，服务把它和运行 ID 关联。服务接受简短的候选内容，本次提交保持来源指向的数据在原处。

```json
[
  {
    "kind": "hypothesis",
    "key": "screening-length",
    "content": "从有限数据提出短程屏蔽假设，待独立超胞验证。",
    "source": "results/scientific-review.json"
  },
  {
    "kind": "task",
    "key": "next-control",
    "content": "核实固定电子阈值下的对照构型。",
    "source": "reports/next-actions.md",
    "expires_at": "2030-01-02T11:00:00+08:00"
  }
]
```

- `kind` 可为 `fact`、`hypothesis`、`decision`、`process`、`experience`、`failure` 或 `task`。事实候选默认标为 `unverified`。选中的事实经人工核对后，可用 `verify-fact` 记录核对者、证据和理由。争议中的事实需要先用 `resolve` 选择版本。
- 每批最多 64 条。单条内容上限为 3000 字符。字段或来源不合格会拒绝整批。同一项目、类型和键的相同内容经换行规范化及去除首尾空白后归为一个版本，来源按运行 ID 与定位符去重。内容不同的同键记录进入冲突审查。
- `expires_at` 可给出含时区时间。初次记录的到期时间由原版本保留，重复候选只增加来源。系统自动判断明确到期的记忆和已归档版本。文本与物理结论的语义重复或时效由调用者或审查者判定。
- `search`、`recall` 和 `handoff` 均省略已到期条目。可通过 `inspect` 检查过期版本和证据。

Python 调用者可复用 `MemoryService(state_dir).context(project, query)` 取得带证据的 Markdown，也可用 `ingest_run(project, run_id, candidates)` 提交一批明确候选。服务自行处理事务和持久化。工作流可将上下文提供给经授权的后端。

工作流内的 `memory-capture` 可以从已归档的步骤结果生成待审批的记忆候选。工作流从冻结项目及本地运行记录提供来源，并在批准后写入整批候选。 [审批并保存项目记忆](RESEARCH_WORKFLOW.md#审批并保存项目记忆)

## 本地 MCP

可选 stdio 服务使用官方 MCP Python SDK v2。安装后，MCP 客户端可用下面的进程命令接入指定项目，并调用只读的 `memory_recall`。在客户端配置里使用 Python 可执行程序和状态目录的绝对路径。 [MCP Python SDK 的 stdio 客户端](https://py.sdk.modelcontextprotocol.io/client/transports/)

```sh
python -m pip install -e ".[mcp]"
python -m phyaos.memory_mcp --state-dir /absolute/path/to/state --project study-a
```

服务在 CLI、Python API 或 stdio 调用中使用同一种检索和预算规则。项目范围由启动参数固定。候选提交和人工审核通过本地 CLI 或 Python API 执行。

```sh
python -m unittest discover -s tests -p 'test_memory*.py' -v
```
