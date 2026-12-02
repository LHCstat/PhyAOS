# 已发布工具发现

`phyaos.tool_discovery` 提供本地 Python API。准备一组操作者准许调用的工具名称与版本、任务关键词和 JSON 输入。在已安装 `[tools]` 依赖并提供 Tool Factory 状态目录的环境中运行以下示例。

```python
from pathlib import Path

from phyaos.tool_discovery import discover_tools, invoke_discovered_tool
from phyaos.tool_factory import ToolFactory

factory = ToolFactory(Path(".phyaos/runs"))
allowed = [("periodic-coordination", 1)]
payload = {"cutoff": 1.0, "cell_lengths": [4.0, 4.0, 4.0], "positions": [[0, 0, 0], [0.5, 0, 0]]}
report = discover_tools(factory.registry, "periodic coordination", payload, allowed=allowed)
if report["status"] == "matched":
    receipt = invoke_discovered_tool(factory, report["selected"], payload, allowed=allowed)
```

将 `allowed` 和 `payload` 设置为实际的授权版本与其输入 Schema 对应值。发现过程按名称、标签和描述中命中的不同关键词数量排名。文本经过 Unicode 规范化和大小写折叠，关键词可用空白或连字符分隔。版本须出现在授权名单中、已发布、通过评价并采用 `json-stdio` 权限。输入须符合已发布版本的 Schema。

`matched` 提供唯一首选及其版本、输入摘要和发布证据。`ambiguous` 表示多个版本同居首位，`no_match` 表示没有符合条件的版本。后两种状态的 `selected` 为 `null`。`matches` 给出兼容版本的命中词和分数，`excluded` 按授权版本记录原因。`not_published` 表示该版本没有发布，`not_approved` 表示已发布记录缺少合格评价或相应权限，`keyword_mismatch` 和 `input_schema_mismatch` 分别记录关键词及输入 Schema 不匹配。空名单表示授权范围为空。

调用前重新校验操作者名单、输入摘要和已发布版本的合同、源码、评价、镜像等标识。执行沿用该版本审核时固定的本地 Docker 镜像，输入和输出沿用 Tool Factory 的 JSON Schema 校验。可传入与 Tool Factory 一致的时限、取消及日志目录。当前契约覆盖已发布工具的离线发现，生成、评价和发布继续使用 [Tool Factory](../README.md#科研工具工厂) 的独立流程。
