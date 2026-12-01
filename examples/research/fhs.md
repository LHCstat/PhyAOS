# FHS 2005 数值复现

复算离散布里渊区中的 Chern 数并验算归档。在审查步骤记录最终验收者。

```phyaos-plan
{
  "schema_version": 1,
  "project": "fhs-reproduction",
  "max_seconds": 600,
  "steps": [
    {"id": "fhs", "action": "reproduce", "timeout": 120, "inputs": {"study": "fhs-2005"}},
    {"id": "verify", "action": "verify-reproduction", "timeout": 120, "after": ["fhs"],
     "inputs": {"directory": {"$step": "fhs", "field": "directory"}}},
    {"id": "review", "action": "assert-equal", "after": ["verify"], "approval": true,
     "inputs": {"actual": {"$step": "verify", "field": "qualification"}, "expected": "qualified"}}
  ]
}
```
