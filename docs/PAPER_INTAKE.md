# 论文来源与证据清单

论文复现可先冻结一份来源清单，记录论文、补充材料、代码和数据。清单区分公开定位符和已取得的本地字节。后续任务使用同一份清单摘要绑定输入。

## 输入

清单使用 `schema_version` 1 和非空 `sources` 数组，至少包含一个 `manuscript`。每个来源有唯一的小写 `id` 和 `role`，并提供至少一项 DOI、arXiv ID、HTTPS URL 或相对本地路径。角色可为 `manuscript`、`supplement`、`code` 或 `data`。

```json
{
  "schema_version": 1,
  "sources": [
    {"id": "article", "role": "manuscript", "doi": "10.1234/example", "path": "article.pdf"},
    {"id": "notes", "role": "supplement", "path": "extras/notes.txt"},
    {"id": "code", "role": "code", "path": "code-export"},
    {"id": "dataset", "role": "data", "url": "https://example.org/dataset"}
  ]
}
```

`doi` 接受 DOI 本身或 HTTPS DOI 解析地址。`arxiv` 接受现代或旧式标识及 HTTPS 摘要或 PDF 链接，保留明确版本。`url` 记录原始 HTTPS 地址，禁止嵌入凭据。使用可公开引用的稳定地址。 [arXiv 标识规则](https://info.arxiv.org/help/arxiv_identifier.html)

本地 `path` 必须是根目录内以 `/` 分隔的相对路径。目录收录全部常规文件和子目录，包含空目录。链接、重解析点和特殊文件拒绝冻结。目录仍处于修改中时，先准备稳定的本地副本。`sha256` 可指定预期文件摘要或本契约的目录摘要。

## 冻结与复验

```sh
python -m phyaos paper freeze sources.json --root local-study-evidence > frozen-sources.json
python -m phyaos paper verify frozen-sources.json --root local-study-evidence --sha256 PINNED_SHA256
```

```python
from pathlib import Path
from phyaos.paper_intake import freeze_paper_manifest, verify_paper_manifest

root = Path("./local-study-evidence")
snapshot = freeze_paper_manifest(manifest, root)
pin = snapshot["manifest_sha256"]
verify_paper_manifest(snapshot, root, expected_sha256=pin)
```

单文件记录原始文件字节的 SHA-256 及字节数。目录记录按相对路径排序的条目，摘要采用规范化 JSON 后计算 SHA-256。只有远程定位符的来源得到 `reference_only`。快照摘要覆盖整个规范化来源和证据，独立保存的 `expected_sha256` 可绑定本次验证。快照路径均为相对路径。

来源核对可通过 CLI 和 Python API 执行。记录的 DOI、arXiv 或 URL 保留为声明来源。内容取得、PDF 提取、分析与科学结果验收由后续流程处理。
