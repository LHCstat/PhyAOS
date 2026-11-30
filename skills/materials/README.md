# 计算材料学 Agent 技能库

每个目录都是一个可独立加载的 Agent Skill。将所需的目录整体复制到目标 Agent 的技能目录，保留 SKILL.md、scripts 和用例的相对位置。[Agent Skills 规范](https://agentskills.io/specification)

| Skill | 负责的判断 |
| --- | --- |
| [vasp-input-review](vasp-input-review/SKILL.md) | VASP 物种顺序、DFT+U 参数对齐和取值约定 |
| [vasp-convergence](vasp-convergence/SKILL.md) | 根据运行类型和输出证据解释电子及离子收敛 |
| [vasp-error-recovery](vasp-error-recovery/SKILL.md) | 归类输出中的故障信号，保留原始证据 |
| [defect-formation-energy](defect-formation-energy/SKILL.md) | 核对缺陷形成能的符号、参照和带电修正 |
| [crystal-symmetry](crystal-symmetry/SKILL.md) | 验证给定的晶体对称操作与周期位点映射 |
| [vacancy-enumeration](vacancy-enumeration/SKILL.md) | 用显式对称信息整理静态空位构型 |
| [wannier90-workflow](wannier90-workflow/SKILL.md) | 核对 MLWF 的能带计数和解纠缠能量窗 |
| [tight-binding-analysis](tight-binding-analysis/SKILL.md) | 检查 Wannier 实空间哈密顿量的格式及厄米性 |
| [slurm-management](slurm-management/SKILL.md) | 解读已有的 Slurm 状态和退出码 |
| [cluster-expansion](cluster-expansion/SKILL.md) | 核对簇展开数据组合、留出集和预测误差 |
| [scientific-validation](scientific-validation/SKILL.md) | 判断给定数值序列能否支持收敛结论 |

每个脚本接受所选 Skill 文档定义的 UTF-8 JSON 对象文件。读取 stdout 的 JSON。status 为 pass 时表示输入满足该脚本所检查的条件，为 fail 时表示已发现冲突或失败证据，为 unknown 时表示现有输入不足以判断。各目录的 cases.json 保存可复跑的示例。

~~~sh
python -I skills/materials/vasp-input-review/scripts/check.py input.json
python -m unittest discover -s tests -p test_materials_skills.py -v
~~~

目录级测试从临时位置独立加载各 Skill 并执行样例。验证只用用户提供的文本、结构和数值，不需要 VASP、Wannier90 或 Slurm 的连接。
