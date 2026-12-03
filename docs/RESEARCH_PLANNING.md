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

## 依据独立评价发起下一轮

独立评价方保存 UTF-8 JSON 文件，包含整数 `schema_version: 1`、上轮的 `plan_sha256`、`status` 和 `feedback`。评价状态为 `satisfied` 或 `revise`。评价方应在规划前确认反馈可提供给下一轮规划器。文件上限为 64 KiB，反馈为最多 4096 UTF-8 字节的非空文本。

```sh
python -m phyaos research-plan revise request.json adoption.json evaluation.json --request-sha256 PINNED_REQUEST_SHA256 --adoption-sha256 PINNED_ADOPTION_FILE_SHA256 --evaluation-sha256 PINNED_EVALUATION_FILE_SHA256 --remaining-seconds 60 --remaining-rounds 2 > revision.json
```

```python
from phyaos.research_planning import revise_planning_request

revision = revise_planning_request(
    request,
    adoption_path.read_bytes(),
    evaluation_path.read_bytes(),
    expected_request_sha256=request_pin,
    expected_adoption_sha256=adoption_file_pin,
    expected_feedback_sha256=evaluation_file_pin,
    remaining_seconds=60,
    remaining_rounds=2,
)
```

修订入口复验独立保管的请求摘要、采用文件和评价文件的原始字节 SHA-256。上轮执行计划包含在采用记录中，系统复验其计划摘要和原始请求关联。修订报告保留这四个摘要和操作者提供的剩余分配。若评价已满足目标，返回 `satisfied`。若需要修订但剩余时间或轮数为零，返回 `budget_exhausted`。两种情况下 `next_request` 都为空。

若需要修订且有剩余分配，返回 `next_round`。将 `next_request` 交给既有的提议与审核流程。子请求沿用原项目、动作范围及并行上限，时间上限取上轮与剩余分配的较小值，目标附上已审核反馈与上轮计划摘要。轮次与总时限的剩余分配由操作者提供，各轮执行仍由调度器执行自身的预算约束。

## 持久化多轮规划预算

在把首轮请求交给规划器之前，初始化本地会话，指定整个会话的墙钟时限和轮次上限。轮次上限包含首轮，范围为 1 至 10 000。首轮请求须用独立保存的摘要核验，其原有时限也须在会话总时限内。

```sh
python -m phyaos research-plan init-session session.json request.json --request-sha256 PINNED_REQUEST_SHA256 --max-seconds 600 --max-rounds 3
python -m phyaos research-plan revise-session session.json request.json adoption.json evaluation.json --request-sha256 PINNED_REQUEST_SHA256 --adoption-sha256 PINNED_ADOPTION_FILE_SHA256 --evaluation-sha256 PINNED_EVALUATION_FILE_SHA256 > revision.json
```

`revise-session` 核验当前请求及两份独立冻结的证据，再用会话期限和已完成轮次数计算剩余分配。等待规划、人工审核和本次证据校验均占用墙钟时间，剩余秒数向下取整。若返回 `next_round`，将 `next_request` 存为下一轮请求，继续采用外部规划并独立评价。每次只接受当前轮的请求。相同证据重试最近一次修订可取回已记录的回执，回执里的剩余预算是当时的快照。首次输入完全相同的初始化重试会返回现有状态。

会话文件由操作者保管，CLI 使用锁和原子替换写入记录。推进时发现系统时钟早于上次记录则拒绝推进。评价已满足目标，或仍需修订但预算耗尽时，保存终止回执。超时后提交的评价仍要核对计划与证据摘要。

会话只为规划交接分配后续轮次的时间和次数。`research` 独立执行其已冻结的计划时限，操作者仍须在执行前核对总时限并控制模型调用额度。提供计划、运行步骤、独立评价与提交反馈沿用各自的入口和审批。
