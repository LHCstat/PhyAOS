# 论文主张与复现目标

`freeze_paper_claims` 将研究者或 Agent 提供的主张、原文位置和目标选择绑定到已冻结的论文来源清单。输入是本地来源根目录、冻结清单、结构化标注以及独立保存的清单 SHA-256。调用会复验来源并重新提取可引用的正文和补充材料。 [论文来源与提取](PAPER_INTAKE.md)

```sh
python -m phyaos paper freeze-claims frozen-sources.json annotations.json --root local-study-evidence --sha256 PINNED_MANIFEST_SHA256
```

```python
from phyaos.paper_claims import freeze_paper_claims

report = freeze_paper_claims(
    frozen_sources, source_root, annotations,
    expected_manifest_sha256=independently_saved_manifest_sha256,
)
```

标注使用整数 `schema_version` 1。以下合成例子中的第一段正好以 `E = 3 eV.` 开头。

```json
{
  "schema_version": 1,
  "claims": [
    {
      "id": "energy",
      "kind": "result",
      "summary": "建议把这个能量值作为复现目标。",
      "spans": [
        {
          "source_id": "article",
          "document_path": "article.md",
          "ordinal": 1,
          "start": 0,
          "end": 9,
          "excerpt": "E = 3 eV."
        }
      ]
    }
  ],
  "selected_target_ids": ["energy"]
}
```

主张类别为 `research_problem`、`result`、`model`、`parameter`、`boundary_condition` 和 `numerical_method`。每项主张需要非空摘要、唯一标识和至少一段原文。标识从小写字母开始，接下来可用小写字母、数字、下划线和连字符，最多 63 个字符。目标列表可为空，每个所选标识须唯一并对应一项已列出的主张。

从文本提取报告的来源 `id`、文档 `path` 和段落 `ordinal` 填写位置。PDF 序号从 1 开始，保持物理页顺序。UTF-8 文本及 Markdown 使用序号 1。偏移量按提取文本的 Unicode 码点从 0 计数，起点包含在内，终点排除在外，对应 Python 的 `text[start:end]`。提取器将换行统一为 LF。只有状态为 `extracted` 的段落可引用，摘录必须逐字匹配所选片段。

报告保留 `manifest_sha256`、按标识排序的主张、排序后的所选目标，以及每段摘录的实际位置、文档字节 SHA-256、整段提取文本 SHA-256、提取契约版本、PhyAOS 版本和可用的 PDF 解析器版本。文本摘要使用规范化 JSON 字符串计算。每个主张的摘录按位置排序，`claims_sha256` 覆盖其余所有报告字段的规范化 JSON。

主张状态为 `proposed`。摘要的科学解释、量化标准和再现结果由独立评估负责。含摘录的结果应与所引用的来源遵循同样的数据分享范围。 [量化评估](PAPER_EVALUATION.md)
