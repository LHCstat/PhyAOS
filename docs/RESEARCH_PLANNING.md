# 外部科研规划交接

科研目标可以交给操作者选择的规划器。PhyAOS 冻结规划请求，离线校验对方返回的 JSON 步骤，并生成可交给科研调度器的计划。请求、提议和执行计划的摘要可随实验记录保留。操作者决定是否把研究目标交给外部服务，以及是否执行返回的计划。

## 冻结请求和接收提议

```sh
python -m phyaos research-plan prepare goal.md --project convergence-check --action assert-equal --max-seconds 120 --parallelism 1 > request.json
python -m phyaos research-plan adopt request.json proposal.json --sha256 PINNED_REQUEST_SHA256 > adoption.json
```

```python
from phyaos.research_planning import adopt_planning_proposal, prepare_planning_request

request = prepare_planning_request(
    "核对两次计算所用的自洽收敛阈值是否相同。",
    "convergence-check",
    allowed_actions=["assert-equal"],
    max_seconds=120,
    parallelism=1,
)
request_pin = request["request_sha256"]

proposal = {
    "schema_version": 1,
    "request_sha256": request_pin,
    "steps": [{
        "id": "compare-thresholds",
        "action": "assert-equal",
        "inputs": {"actual": 1e-6, "expected": 1e-6},
    }],
}
adoption = adopt_planning_proposal(request, proposal, expected_request_sha256=request_pin)
```

实际操作时，操作者将 `request_sha256` 与发送给规划器的请求分开保存。请求的 `actions` 只列出获准动作的名称、输入字段和审批要求。提议只含整数 `schema_version`、`request_sha256` 和普通科研工作流的 `steps`。PhyAOS 复验冻结摘要，校验动作、输入字段、步骤依赖、条件和审批，并把请求中的目标、项目、总时限和并行度写入计划。每个动作仍按调度器的契约解释输入，剩余墙钟时间约束实际单步超时。 [科研工作流动作说明](RESEARCH_WORKFLOW.md#计划与动作)

## 验证并提交调度

```sh
python -m phyaos research adoption.json --plan-sha256 PINNED_PLAN_SHA256
```

恢复时仍使用同一保存文件和计划摘要，可在命令末尾加 `--approve STEP REVIEWER`。现有 Markdown 工作流也可通过原入口执行。

```python
from pathlib import Path

from phyaos.research_planning import validate_adopted_plan
from phyaos.research_workflow import ResearchWorkflow

plan_pin = adoption["plan_sha256"]
plan = validate_adopted_plan(adoption, expected_plan_sha256=plan_pin)
result = ResearchWorkflow(Path(".phyaos/runs")).run(plan)
```

审阅计划后另存 `plan_sha256`，以此核对待运行计划的完整性。采用记录里的 `request_sha256` 和 `proposal_sha256` 用于回溯，核对这两项需保留原始请求和提议。PhyAOS 复验计划格式、注册动作和必要审批。科研结论由运行证据与后续评分判断。

规划文件上限为 1 MiB，计划 JSON 最深 32 层。采用记录额外包含一层外部对象。CLI 使用紧凑的规范化 JSON 输出，保存后可直接读回。

需要审批的动作仍在运行时等待审批。若选择 `agent-run`，调度器还要求独立的操作者许可和调用额度。若采用依赖输出指定记忆项目，调度器会在解析输入后核对该项目与工作流的项目一致。
