# PhyBench 离线对照契约

`phyaos.phybench` 可读取任意科研 Agent 执行器和独立评分器生成的记录。`freeze_manifest(manifest)` 先冻结实验条件，`compare_results(frozen, results)` 随后汇总配对结果。两者接收 JSON 兼容的 Python 数据并返回字典。

FHS 2005 的接力预演清单和实际证据边界见[实验验收](VALIDATION.md#phybench-配对设计)。

```sh
python -m phyaos bench freeze manifest.json > frozen.json
python -m phyaos bench compare frozen.json results.json > report.json
```

## 冻结实验

v1 清单可以用以下合成场景查看字段形状。

```json
{
  "schema_version": 1,
  "evidence_kind": "fixture",
  "baseline": "native",
  "controls": {
    "model": "provider-model-id",
    "model_version": "pinned-version",
    "permissions": ["read-workspace"],
    "budget": {"seconds": 120, "tokens": 2000, "cost_usd": 0.25}
  },
  "arms": [
    {"id": "native", "features": []},
    {"id": "with-memory", "features": ["memory"]},
    {"id": "without-memory", "features": ["skills", "autoresearch"]}
  ],
  "tasks": [{
    "id": "two-level-system",
    "category": "quantum-mechanics",
    "seeds": [10, 11],
    "input": {"parameters": {"coupling": 1}},
    "rubric": {"evaluator": "pinned-evaluator-id", "tolerance": 0.000001}
  }]
}
```

共享控制字段记录准确的模型版本、工具权限及每次运行的时间、Token 和美元额度。每个对照组都执行同一任务和种子组合。可给每个组设置实际启用的模块列表，并指定原生 Agent 或完整框架作为对照组。`CATEGORIES` 导出 P2-08 的十二项任务类别。`evidence_kind` 使用 `fixture` 或 `observed`，由记录者声明。

`freeze_manifest` 对组、任务、权限、模块和种子排序，拒绝重复 ID 和种子。任务输入及评分规则中的数组保留顺序。此函数返回规范化的 `manifest`、`manifest_sha256`、`controls_sha256` 以及每项任务的 `task_digests`。摘要使用按键排序的 ASCII JSON 和 SHA-256。将冻结清单存档。评分器、版本和评分数据可由清单持有者按实验设计单独提供给评价端。

## 派发与独立评分

```sh
python -m phyaos bench plan frozen.json --sha256 PINNED_MANIFEST_SHA256 > run-requests.json
python -m phyaos bench evaluator-request frozen.json one-run.json --sha256 PINNED_MANIFEST_SHA256
python -m phyaos bench record frozen.json one-run.json observation.json --sha256 PINNED_MANIFEST_SHA256 > scored-row.json
```

调度方从 `run-requests.json` 中选取一条独立请求存入 `one-run.json`。评分请求含评分规则，只提供给独立评分器。保存评分器输出的原始字节为 `observation.json`，将已绑定的结果行汇总为供 `bench compare` 读取的 JSON 数组。CLI 拒绝读取会改变十进制数值的 JSON 浮点字面量。

```python
from phyaos.phybench import evaluation_request, plan_runs

requests = plan_runs(frozen, expected_manifest_sha256=independently_saved_manifest_sha256)
request = requests[0]
scoring_request = evaluation_request(
    frozen, request, expected_manifest_sha256=independently_saved_manifest_sha256,
)
```

调度方先核对独立保存的清单摘要，再按组标识、任务标识、种子的顺序生成全部运行请求。每份请求是可以保存为 JSON 的独立快照，提供组和模块、任务及类别、种子、该任务输入、固定模型版本、权限、时间、Token 和美元额度。`run_sha256` 将请求的内容绑定到这次冻结。改动请求副本后，原派发绑定仍要求原有内容。

可信调度方只将单次请求交给对应候选执行器，将冻结清单和评分规则保留给评估端。请求仅含候选输入与运行绑定，评分规则及其他组的输出分别存放。SHA-256 绑定不提供机密性或访问权限。调度方负责分发边界以及实际执行中的模型、权限和预算约束。

评估端使用相同的独立清单摘要调用 `evaluation_request`。接口复验组、任务、种子、模块、控制、输入及完整运行绑定，返回该项任务的冻结 `rubric`、`run_sha256` 和结果所需的 `arm`、`task`、`seed`、`manifest_sha256`、`controls_sha256`、`input_sha256`、`rubric_sha256`。评估端核对相应运行证据，独立评分后保存观测文件。运行绑定固定派发内容，执行器和评估端负责核验实际运行与实验产物。

## 结果记录

评分观测是至多 1 MiB 的 UTF-8 JSON 对象，含 `run_sha256`、`status` 和 `metrics`。未完成状态还须填写非空的 `failure_reason`。保留评估端写出的观测文件原件，可用以下函数生成对应的比较记录。

```python
from pathlib import Path

from phyaos.phybench import record_result

row = record_result(
    frozen, request, Path("scorer-observation.json").read_bytes(),
    expected_manifest_sha256=independently_saved_manifest_sha256,
)
```

函数复验冻结清单、派发请求与观测中的 `run_sha256`。组、任务、种子和各绑定摘要取自冻结清单和已验证的派发请求。`evidence_sha256` 按评分文件的原始字节计算。空白、换行或 UTF-8 BOM 的改变会改变该摘要。重复 JSON 键和无法保留原十进制值的浮点数会触发错误。缺省或 `null` 成本保留为未知，数值 `0` 表示评分器报告的零成本。

此步骤核验了评分观测的格式、运行绑定和原件字节。评分器的可信性、实验产物和指标推导由可信评估端核查。

每条记录包含 `arm`、`task`、`seed`、`status`、`metrics`、`evidence_sha256`，以及和冻结清单一致的 `manifest_sha256`、`controls_sha256`、`input_sha256`、`rubric_sha256`。`evidence_sha256` 指向执行器或评分器保存的证据。比较函数核对摘要字段，外部证据由记录者随报告保存。出现不同的控制、评分规则、实验输入，或重复和未计划的结果时，报告生成会报错。

- `status` 可为 `completed`、`failed`、`timed_out`、`interrupted` 或 `blocked`。未完成记录附 `failure_reason`。没有结果记录的预期组、任务和种子在报告中显示为 `missing`。
- 完成记录提供归一化到 0–1 的 `correctness`、`reliability`、`reproducibility`。可加入相同量纲的 `recovery` 和 `continuity`。
- `elapsed_seconds`、`tokens`、`cost_usd`、`human_interventions` 可缺省或为 `null`。已知零成本使用 `0`。

## 解读报告

报告保留全部计划配对，以及每次运行的状态、失败原因和证据摘要。`raw_completion_rate` 和 `raw_observed_completion_rate` 分别以计划次数和已有结果次数为分母，分子均为报告执行完成的次数。`budget_verified_completion_rate` 以时间、Token 和费用均有测量的次数为分母。分子是这些记录中完成且实际耗用未超过额度的次数。分母为零时该字段为 `null`。预算测量不完整的完成次数和质量分布分别保存在 `budget_unverified_completions` 与 `budget_unverified_quality`。

预算内完成度的 `qualified_completion` 配对差异要求两端均有完整的预算测量。`raw_paired_completion_delta` 使用有观察记录的配对汇总运行状态差异。主质量指标的配对差异要求同任务、同种子的两条记录均完成且可核实未超额。资源消耗使用两端均有对应测量的结果，包含已观察到的失败。每项差异给出配对数、均值、最小值、最大值及样本标准差。单个配对保留描述性统计，样本标准差为 `null`。报告按组保留已知费用总额与未知费用数。没有费用测量时总额为 `null`。

`comparisons` 保留每个组相对冻结对照组的逐配对差异及退步项。主质量或预算内完成度分数降低、已测资源消耗增加均列入退步。原始执行结果从完成变为未完成的配对另计入 `pairs_with_raw_completion_regressions`。合成清单用于校验契约和计算规则。真实效果取决于执行器证据、独立评分及实际实验设计。
