# 论文量化评估

P2-07 的量化评估模块使用冻结的评分标准，对外部提供的测量记录作确定性比较。评审方应先固定 intake 生成的 `manifest_sha256`，将其作为评分标准的 `paper_manifest_sha256`，从该论文证据制定指标，再独立保管 `rubric_sha256`。评分时通过 `expected_rubric_sha256` 传入该固定值。评估会验证评分标准的摘要、论文绑定和尝试记录的摘要字段。

```sh
python -m phyaos paper freeze-rubric rubric.json > frozen-rubric.json
python -m phyaos paper assess frozen-rubric.json attempt.json --sha256 PINNED_RUBRIC_SHA256
```

CLI 拒绝加载会改变输入十进制数值的 JSON 浮点数字面量，例如被读成零的 `1e-400`。成功生成报告时退出状态为 0，科研结果看报告的 `status`。无效输入和不匹配的摘要触发错误退出。

```python
from phyaos.paper_evaluation import evaluate_paper_attempt, freeze_paper_rubric

rubric = freeze_paper_rubric({
    "schema_version": 1,
    "paper_manifest_sha256": trusted_paper_manifest_sha256,
    "metrics": [{
        "id": "band_gap",
        "required": True,
        "unit": "eV",
        "target": 0.30,
        "absolute_tolerance": 0.02,
    }],
})
report = evaluate_paper_attempt(
    rubric,
    external_attempt,
    expected_rubric_sha256=independently_pinned_rubric_sha256,
)
```

上面的目标和容差是合成例子。`external_attempt` 为 JSON 对象，包含整数 `schema_version: 1`、`attempt_id`、`paper_manifest_sha256`、`rubric_sha256` 与 `measurements` 数组。每行记录使用唯一的 `metric_id` 对应评分指标，提供 64 位十六进制 `evidence_sha256`，并按状态填写字段。

| 记录 `status` | 附加字段 | 含义 |
| --- | --- | --- |
| `measured` | `value`、`unit` | 提供测量值及其单位的证据摘要 |
| `resource_limit` | `reason` | 提供已知资源限制的说明及其证据摘要 |

每个指标有唯一标识、必选标记、字面匹配的单位、目标及非负绝对容差。指标和尝试标识使用小写字母开头，后续可用小写字母、数字、连字符或下划线，最多 63 个字符。数值采用 Python JSON 的整数或浮点数且在有限浮点范围内。系统将这些值的十进制表示用于精确的绝对误差比较，容差包含边界。相同单位且误差在容差内得到 `pass`，单位不符或误差越界得到 `false`，缺少记录得到 `missing`。提交的资源受限行得到 `resource_limit`。可选指标逐项展示。

报告包含论文、评分标准和规范化尝试记录的 SHA-256 摘要，以及逐项状态、原因和必选指标状态计数。评分标准的指标和尝试记录的测量分别按指标标识排序后计算摘要。可以通过字符串字段 `absolute_error` 读取同单位测量的精确误差。

| 整体 `status` | 必选指标条件 |
| --- | --- |
| `fully` | 全部通过 |
| `partially` | 至少一项通过且其余指标至少有一项未通过 |
| `failed` | 无通过项且至少一项为 `false` |
| `resource_limit` | 通过项和 `false` 项均为零，且至少一项记录资源受限 |
| `insufficient` | 全部缺少测量记录 |

## 本地证据字节核验

```sh
python -m phyaos paper assess frozen-rubric.json attempt.json --sha256 PINNED_RUBRIC_SHA256 --evidence-root measurement-evidence
```

设定 `evidence_root` 时，每条已提交的 `measured` 和 `resource_limit` 记录都需对应 `ROOT/<evidence_sha256>` 下的常规文件。文件名使用小写的 64 位十六进制摘要且省略扩展名。可选指标的记录也需要证据。评估使用原始文件字节计算 SHA-256，拒绝缺失、摘要不符、符号链接、重解析点及非常规文件。

```python
from pathlib import Path

report = evaluate_paper_attempt(
    rubric,
    external_attempt,
    expected_rubric_sha256=independently_pinned_rubric_sha256,
    evidence_root=Path("measurement-evidence"),
)
```

成功时，`evidence_verification` 的 `mode` 为 `local_sha256`，`files` 为核验通过的不同文件摘要数。省略 `evidence_root` 时报告沿用原有字段。量化判定依据评分方提交的数值和单位，复现工作流负责独立核验数值来源、文件内容与科研结论。
