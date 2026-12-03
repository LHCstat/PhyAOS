# PhyAOS

PhyAOS 是面向计算物理的模型无关 Agent 框架。它将数值复现、材料数据分析和工具调用编排为可恢复的科研工作流，并为每次计算保存输入、版本、评价结果和来源。支持 Codex CLI、Claude Code 和 Antigravity，也可在本机独立执行数值示例。 [开发与验收记录](PROJECT_STATE.md) · [版本变更](CHANGELOG.md)

[快速开始](#快速开始) · [科研工作流](#科研工作流) · [物理规律发现](#自动发现物理规律) · [论文复现](#计算物理论文复现) · [PhyBench](#phybench) · [科研工具工厂](#科研工具工厂) · [验证](#验证)

## 架构总览

```mermaid
flowchart TD
    accTitle: PhyAOS 架构总览
    Task["科研任务、计算数据或论文"] --> CLI["PhyAOS CLI"]
    CLI --> Flow["工作流调度 · 依赖、审批与恢复"]
    CLI --> Direct["单项命令 · Agent、分析与工具"]
    Flow --> Compute["本地计算与独立评价"]
    Flow --> Agents["Agent 适配器 · Codex、Claude Code、Antigravity"]
    Flow --> Tools["已批准工具 · 固定版本与 Docker"]
    Direct --> Compute
    Direct --> Agents
    Direct --> Tools
    Flow <-->|项目上下文与结果| Memory[("SQLite 项目记忆")]
    Compute --> Evidence[("本地证据 · 日志、报告与 SHA-256")]
    Agents --> Evidence
    Tools --> Evidence
```

按任务选择入口。带依赖与审批的研究用 `research`，单次 Agent 任务用 `run`，专项分析可直接调用相应命令。执行和证据默认保存在 `.phyaos/runs/`。 [模块与数据契约](docs/ARCHITECTURE.md)

## 快速开始

准备 Git 与 Python 3.11、3.12 或 3.13，从 `main` 克隆项目并创建虚拟环境。

```sh
git clone --branch main https://github.com/LHCstat/PhyAOS.git
cd PhyAOS
python -m venv .venv
```

首次体验可运行 FHS 2005 陈数复现。工作流会执行本地数值计算，再独立验证归档。这条路径只需要安装科研依赖。

**Linux**

```bash
.venv/bin/python -m pip install -e ".[research]"
.venv/bin/python -m phyaos research examples/research/fhs-goal.md
```

**Windows PowerShell**

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[research]"
.\.venv\Scripts\python.exe -m phyaos research examples/research/fhs-goal.md
```

命令返回包含 `directory` 与 `status` 的 JSON。打开 `directory` 下的 `report.md` 查看每步状态与证据。下文使用 `python` 表示当前虚拟环境的 Python。基础安装使用 `python -m pip install .`。可选依赖按用途安装，`.[all]` 包含 `skills`、`research`、`tools` 和 `papers`。Julia 支持的 PySR 与 MCP 传输依赖分别通过 `.[pysr]` 和 `.[mcp]` 安装。

### 选择 Agent 后端

先用 `backend doctor` 检查 PATH 上能否找到本机后端。真实运行需要相应 CLI 已认证，并消耗所选账户的额度。选择其中一个后端执行，`--repo` 指向有至少一个提交的 Git checkout。

~~~sh
python -m phyaos backend doctor
python -m phyaos run examples/smoke.md --backend codex --repo .
python -m phyaos run examples/smoke.md --backend claude --repo .
python -m phyaos run examples/smoke.md --backend antigravity --repo .
~~~

后端能力与运行条件见 [Backend Capabilities](docs/BACKEND_CAPABILITIES.md) · [验证](#验证)。

## 科研工作流

已有显式计划时可直接运行 `research`。一般科研目标可用 `research-plan prepare` 冻结允许的动作、并行度和时间上限，然后用 `research-plan adopt` 审核外部规划器提供的步骤。需要后续迭代时，`research-plan revise` 核对上一轮采用记录与独立评价的摘要，按剩余时间和轮次生成下一轮请求。

```mermaid
flowchart TD
    accTitle: 科研计划的执行、审批与修订
    Goal["一般目标 · 冻结请求与审核计划"] --> Plan["冻结的执行计划"]
    Input["显式 Markdown 计划或 FHS 示例"] --> Plan
    Plan --> Steps["按依赖执行并保存状态"]
    Steps --> Review["遇到审批步骤时暂停"]
    Review -->|批准后恢复| Steps
    Steps --> Evidence["工作流报告与运行证据"]
    Evidence --> Score["独立评价"]
    Score --> Revise{"需要修订且有剩余额度？"}
    Revise -->|是| Next["生成下一轮规划请求"]
    Revise -->|达标或额度用尽| Stop["结束本轮规划交接"]
    Next --> Goal
```

`examples/research/fhs.md` 演示显式计划和审批恢复。第一次运行会复现论文、验证归档，并在 `review` 步骤暂停。检查报告后用同一计划批准该步骤，已完成步骤会复用上一次结果。

```sh
python -m phyaos research examples/research/fhs.md
python -m phyaos research examples/research/fhs.md --approve review LOCAL_REVIEWER
```

使用实际审核者名称替换 `LOCAL_REVIEWER`。涉及真实 Agent 时，操作者通过 `--agent-backend` 与 `--max-agent-invocations` 提供许可，并审批对应步骤。 [计划与恢复](docs/RESEARCH_WORKFLOW.md) · [准备、采用和修订命令](docs/RESEARCH_PLANNING.md)

## 运行和恢复

- 默认权限为 read-only。可用 --permission workspace-write 允许后端修改本次 worktree。Codex 使用 CLI 工作区沙箱，Claude Code 使用 --restricted 并限制可用工具，Antigravity 采用 plan 或 accept-edits 模式及厂商支持的终端沙箱。后端行为仍取决于各自配置和宿主环境。只对可信仓库和任务使用本工具。
- --timeout 以秒为单位限制后端墙钟时间，默认 120。Git 命令有独立超时，进程清理可能额外耗时。费用、额度和网络权限由后端及宿主管理。
- 每次运行以已提交的 Git 版本为起点。任务文档可来自任意位置，Agent 能看到的仓库内容以该提交为准。运行结果、后端标准输出和诊断，以及 worktree 均保存在 .phyaos/runs/<run_id>/。可在子命令前通过 --state-dir 指定其他本地位置。
- run 返回一个 JSON 对象。状态 succeeded 表示后端完成并返回可解析的回复，任务本身的正确性由调用者核对。退出码 0、2、3、4、124、130 分别表示成功、输入或前置条件错误、后端缺失、执行失败、超时和中断。
- 用 python -m phyaos show <run_id> 查看历史结果。用 python -m phyaos retry <run_id> 从同一提交重新执行已保存的任务。若进程意外退出并留下 running 记录，确认停止后加 --allow-incomplete。
- 执行目录不会自动删除。需要回收时先检查并保存改动，再对对应路径执行 git worktree remove <worktree>。运行目录可能包含科研任务和模型输出，应留在本地。

后端版本与兼容性、架构选择、已知限制和后续开发进度见 [PROJECT_STATE.md](PROJECT_STATE.md)。持久化记录契约见 [run-v1.schema.json](schemas/run-v1.schema.json)。

## AutoResearch

`optimize` 先评估已有版本，再让指定 Agent 在独立 worktree 中修改候选。独立评价程序可使用预测结果和运行时间打分。训练分数严格改善、达到设定阈值且通过次指标约束时，候选才成为下一轮起点。

```mermaid
flowchart TD
    accTitle: AutoResearch 的候选筛选与留出验证
    Base["已提交的实验基线"] --> Candidate["Agent 生成候选"]
    Candidate --> Train["独立评分器评估训练用例"]
    Train --> Select["按主分数与次指标筛选"]
    Select -->|预算尚有余量| Candidate
    Select -->|搜索结束| Final["原始版与入选版"]
    Holdout["可选留出用例"] --> Check["最终留出比较"]
    Final -->|已配置留出集| Check
    Final -->|未配置留出集| Output["实验版本、评分与报告"]
    Check --> Output
```

使用留出集时，若入选版退步或无法成功评分，`optimize` 会交付通过留出评估的原始版。

~~~sh
python -m phyaos optimize examples/autoresearch/problem.md --backend claude --repo . --experiment examples/autoresearch/experiment.py --evaluator examples/autoresearch/evaluate.py --train-cases examples/autoresearch/train.json --holdout-cases examples/autoresearch/holdout.json --iterations 2 --budget 180 --trust-local-code
~~~

- 实验源码必须已被 Git 跟踪。默认读取仓库根目录的 experiment.py，也可用 --experiment 指定相对路径。Agent 的候选仓库中，这个文件统一命名为 experiment.py。
- 候选从标准输入读入一份 JSON，并向标准输出写入一份 JSON 预测。评价程序从标准输入接收含 cases、predictions、split 和 elapsed_seconds 的 JSON 对象，输出包含有限数值 score 的对象，可附加 metrics 对象。elapsed_seconds 包含进程启动时间，日志应写到标准错误。
- --direction 选择最小化或最大化，默认最小化。--min-improvement 是接受改进的最低幅度。--iterations、--budget 和 --step-timeout 分别约束尝试数、总墙钟预算和单步进程。输入预检完成后开始计时，循环内 Git 与执行步骤共用剩余预算，进程清理可能产生少量额外耗时。
- --jobs 控制每批同时运行的候选数，默认 1。同批候选基于同一个提交。以主分数选择唯一赢家，分数相同取编号较小的候选。没有合格候选时，下一批继续使用原提交。并行运行测得的墙钟时间包含资源竞争。
- 可以重复使用 --guard METRIC:min|max[:MAX_REGRESSION]。每项次指标在训练和留出集上分别参照原始版本，允许的退步默认为零。例如信号示例使用 --guard endpoint_changes:min。
- evaluate.py 与用例在循环开始时读取，按独立进程执行。候选 Git 历史只接收 experiment.py。其他改动留在该次 Agent worktree。每轮收到训练评分和近期尝试摘要，留出评分只出现在最终报告。
- --trust-local-code 启用本地 Python 执行，候选和评价器使用本机进程权限。可改用 --container-image python:3.12-slim，在 Docker 中分别运行每一次候选和评分。需要已存在的无卷声明 Linux 镜像。容器关闭网络，采用只读根目录、非 root 身份、临时目录和资源限制。Agent 后端进程仍使用它自己的宿主沙箱。
- 另有 [信号去噪](examples/autoresearch_signal/problem.md) 和 [图最短路](examples/autoresearch_graph/problem.md) 示例。将命令中的输入文件换为对应目录即可。图最短路可用 --guard false_reachable:min。
- 默认在 .phyaos/runs/labs/<lab_id>/ 生成 report.json、评分诊断、候选 Git 历史和完成后的 best_experiment.py。Agent 运行 ID 可用于 phyaos show。源仓库不会被更新，可从产物目录提取最终版本。

## 自进化 Skills

使用 python -m pip install ".[skills]" 安装 Skill 前置区解析依赖。示例使用 [VASP 收敛检查](examples/skill_evolution/vasp-convergence/SKILL.md) 的一份基线。可以将整个 vasp-convergence 目录复制到临时路径验证首次发布。

~~~sh
python -m phyaos skill capture vasp-convergence examples/skill_evolution/failure.md
python -m phyaos skill capture vasp-convergence examples/skill_evolution/failure_md.md
python -m phyaos skill propose SKILL_DIRECTORY --case ELECTRONIC_CASE_ID --case MD_CASE_ID --backend claude
python -m phyaos skill evaluate DRAFT_ID --evaluator examples/skill_evolution/evaluate.py --train-cases examples/skill_evolution/train.json --holdout-cases examples/skill_evolution/holdout.json --trust-local-code
python -m phyaos skill publish EVALUATION_ID --reviewed-by REVIEWER
~~~

将上一步 JSON 返回的 ID 用于下一步。propose 将候选内容和 Agent 反思存入 .phyaos/runs/skills/drafts/。训练和留出输入均为非空 JSON 数组，用例使用不重叠的字符串 id。评估程序读取含 skill、cases、split 的 JSON 对象，输出 passes 对象，每个用例 ID 对应一个布尔值。内置示例是规则回归测试，用户也可以提供基于独立模型的评估程序。

符合发布条件的候选至少改善一项训练用例，同时保留原版本所有已通过的训练和留出用例。将用例标为 "required": true 可要求候选必须通过，即使原版本从未通过。publish 只更新 propose 时指定的 SKILL.md。修改前比对原始哈希，并按本地记录保留审核人、评价 ID 和新旧哈希。

重新评价同一草案后，发布以最新完成的合格或不合格结论为准。新结论为不合格时，先前的合格评价 ID 已失效。

## 跨 Agent 持久化记忆

使用 memory record 将本地 Markdown 观察、任务或决策保存到按项目隔离的 SQLite 数据库。每条记录必须有来源，例如文件路径、Git 提交或 phyaos 运行 ID。

```mermaid
flowchart LR
    accTitle: 同一项目中的记忆接力
    Note["带来源的研究记录"] --> DB[("项目记忆")]
    Run["已归档的 Agent 结果"] --> Review["预览与审批候选"]
    Review --> DB
    DB --> Recall["检索或导出交接记录"]
    Recall --> Next["同项目的后续工作流或 Agent"]
```

~~~sh
python -m phyaos memory record study-a task next-step progress.md --source run:RUN_ID
python -m phyaos memory search study-a --query 离子收敛
python -m phyaos memory history study-a task next-step
python -m phyaos memory resolve study-a ENTRY_ID --reason "Checked against the original report"
python -m phyaos memory handoff study-a --max-chars 6000 --output handoff.md
~~~

- 数据库默认位于 .phyaos/runs/memory.sqlite3。使用同一 --state-dir 的 Agent 可读取相同项目状态。常用类别是 fact、process、decision、experience 和 task。
- 同一项目、类别和键下的不同正文作为待解决版本保留。搜索和交接呈现当前选择及未解决版本，新的冲突不会自动恢复以前归档的版本。history 保留完整正文、来源和选择理由。
- 文本检索使用 SQLite FTS5，可按中文短语进行部分匹配。记录和查找也可带 --model MODEL --vector FILE。FILE 为 JSON 数组，由调用方用同一嵌入模型生成。余弦排序在本地执行。
- handoff 优先输出冲突、待办和决策。字符预算不足时尽量保留冲突组的所有记录 ID 与来源。--output 创建新的 UTF-8 Markdown 文件，可将该文件作为 phyaos run 的任务输入。

工作流可用 `memory-capture` 审批并登记来自已归档结果的记忆候选。可选的本地 MCP 服务提供只读检索。 [共享记忆与 MCP](docs/MEMORY_SERVICE.md) · [工作流记忆审批](docs/RESEARCH_WORKFLOW.md#审批并保存项目记忆)

## 计算材料学技能库

每个 Skill 都提供可加载的 SKILL.md、独立运行的检查脚本和可复跑用例。[技能目录和用法](skills/materials/README.md)

## 自动发现物理规律

`discover` 从周期 Ni–O 结构计算氧空位距离、局部 Ni–O–Ni 键角、配位和键长畸变。它按训练超胞族整组交叉验证筛选能量公式，对未见超胞族输出误差和恒定能量基线。在提供未标注构型时，报告也会列出候选模型的预测分歧及超出训练范围的特征。

`materials-import` 可以从明确列出本地文件、计算协议和结构等价关系的清单审计 VASP 与 Wannier90 输入，再生成可交给 `discover` 的数据集。 [材料数据清单与用法](docs/MATERIALS_DATA.md)

```mermaid
flowchart TD
    accTitle: 材料数据的分组验证与模型比较
    Inputs["VASP 和 Wannier90 本地数据"] --> Import["审计数据来源与计算协议"]
    Import --> Groups["按独立超胞族拆分"]
    Groups --> Training["训练族 · 特征与整组交叉验证"]
    Groups --> Held["留出族 · 独立误差评估"]
    Training --> Models["候选公式与物理基线"]
    Models --> Held
    Held --> Report["误差、分组结果与预测分歧"]
```

~~~sh
python -m pip install -e ".[research]"
python examples/physics_discovery/synthetic.py vacancy-synthetic.json
python -m phyaos discover vacancy-synthetic.json --autoresearch-dir .phyaos/vacancy-lab
~~~

数据集包含共同的 `target_reference` 和 `samples`。每个样本给出唯一 `id`、超胞族 `group`、`split`（`train` 或 `holdout`）、`energy_ev` 及 `structure`。结构使用以 Å 为单位的 `cell_angstrom`，以及 `sites` 中的元素和分数坐标。至少两个氧空位的位置写入 `vacancies_fractional`。训练至少需要两个族，留出集至少需要一个独立族。程序检查组间由位点重排、共同平移和整数幺模换基产生的周期别名。涉及母相空间群、跨尺寸复制或整体旋转的等价构型，须在拆分前用同一 `configuration_orbit` 归入同族。可用数据集级 `feature_phase` 声明 `initial` 或 `relaxed`，并检查样本和后续候选与该阶段相容。[合成输入样例](examples/physics_discovery/synthetic.py)

报告的比较项包含截距、距离和局部结构基线。提供预先冻结的母相簇相关时，还可计算簇展开基线。每个模型输出训练折的误差范围、留出误差及分组结果，训练折范围用于描述各族带来的波动。 [簇相关及验收条件](docs/MATERIALS_DATA.md)

可通过 `descriptor_settings` 全局设置 `ni_o_cutoff_angstrom` 和 `vacancy_neighborhood_angstrom`。可选 `electronic_features` 声明 `crystal_field_splitting_ev`、`magnetic_moment_mu_b` 或 `hopping_ev`，声明的值随各行的 `electronic` 字段提供。电子结构标量采用一致的参照和规约。倾转是从桥氧角度估算的局部标量。每列特征数值表示物理量与其指定单位量的比值，公式整体输出 eV。可安装 `.[research,pysr]` 并传入 `--backend pysr` 使用 Julia 支持的 PySR 搜索。[PySR 单位](https://pysr.ai/dev/examples/physics)

如需让 Agent 继续优化导出的种子，使用已有的 AutoResearch 入口。启用 `--case-inputs-only` 后，候选 stdin 只包含描述符，独立评分器接收完整用例。种子仓库只提交 `experiment.py`。

~~~sh
python -m phyaos optimize .phyaos/vacancy-lab/problem.md --backend claude --repo .phyaos/vacancy-lab/seed --evaluator .phyaos/vacancy-lab/evaluate.py --train-cases .phyaos/vacancy-lab/train.json --holdout-cases .phyaos/vacancy-lab/holdout.json --case-inputs-only --iterations 1 --trust-local-code
~~~

## 计算物理论文复现

`reproduce fhs-2005` 重算 Fukui、Hatsugai、Suzuki 论文图 1(a–b) 的两张离散网格，验收中间带陈数、逐元胞相位和规范不变性。候选程序用波函数重叠，独立评价器用谱投影算符乘积得到相位。反转边界相位和常数哈密顿量提供两个数值对照。[论文及计算条件](https://arxiv.org/html/cond-mat/0503172v2)

~~~sh
python -m pip install -e ".[research]"
python -m phyaos reproduce fhs-2005
python -m phyaos verify-reproduction .phyaos/runs/reproductions/RUN_ID
~~~

运行返回包含 `directory` 的 JSON。将该目录传给归档验证命令。目录中的 `report.md` 汇总论文来源、假设、相位与对照结果。清单保存冻结任务、脚本、运行日志、原始相位和独立评价的哈希。验证期间会重新运行安装版本的独立评价器，并核对落盘结论与归档的进程输出。

指定 `--review-backend claude` 等可用后端可添加只读 Agent 复核，回执绑定本次证据摘要。也可用 `--materials-dataset` 附上 13 的数据集分析，用 `--slurm-evidence` 附上本地 Slurm 记账副本。后者使用 `job_id` 和以 `observed_at` 排序的 `observations`，每次观测包含复制的 `records`。调度状态单独保存，论文结论由数值评价确定。

### 复核其他论文的证据

用 `paper freeze` 固定来源，再用 `paper extract` 提取本地 PDF 或纯文本，并用 `paper freeze-claims` 把拟议主张锚定到原文片段。评价方用 `paper freeze-rubric` 固定数值、单位及容差。提交测量记录后，`paper assess` 给出分项与整体结果，并可通过 `--evidence-root` 核对测量文件的实际字节。

```mermaid
flowchart TD
    accTitle: 从论文来源到量化评价
    Sources["论文、补充材料、代码与数据"] --> Freeze["冻结来源清单与 SHA-256"]
    Freeze --> Read["提取本地文档文本"]
    Read --> Claims["将拟议主张绑定到原文片段"]
    Freeze --> Rubric["评价方冻结指标、单位与容差"]
    Claims -.->|参考主张和证据| Rubric
    Rubric --> Score["按独立摘要评估"]
    Measurements["提交的测量与原始文件"] --> Score
    Score --> Report["分项结果与证据核验记录"]
```

PDF 文本提取使用 `.[papers]`。使用已有 DOI 或 arXiv ID 可登记来源，本地提取需要提供取得的文件。 [来源清单](docs/PAPER_INTAKE.md) · [原文主张](docs/PAPER_CLAIMS.md) · [量化评估](docs/PAPER_EVALUATION.md)

## PhyBench

PhyBench 在固定模型版本、预算、权限、任务与种子下比较实验组。执行器运行派发请求，评分方使用绑定到同次运行的规则独立评分。比较报告保留失败、缺测、预算超限及退步情况。

```mermaid
flowchart TD
    accTitle: PhyBench 派发、独立评分与配对比较
    Manifest["冻结实验清单"] --> Plan["按组、任务与种子派发"]
    Plan --> Run["候选执行器运行"]
    Manifest --> Rules["评分端获取冻结规则"]
    Plan --> Rules
    Run --> Score["独立评分"]
    Rules --> Score
    Score --> Record["登记评分原件与运行摘要"]
    Record --> Compare["同任务、同种子的配对报告"]
```

`bench freeze` 固定清单，`bench plan` 生成派发请求，`bench evaluator-request` 在评分端复验请求并取得规则。随后用 `bench record` 绑定评分文件，用 `bench compare` 聚合结果。 [输入示例与完整命令](docs/PHYBENCH.md)

## 科学假设竞争

~~~sh
python -m phyaos arena examples/hypothesis_arena/oxygen_vacancy.json
~~~

在同一个输入中给出科学问题、实验、假设和带来源的观测。每个实验声明观测量、方法、单位、预期测量标准差和相对成本。每个假设声明机制、预测均值和标准差，以及能证伪它的预测实验。每条观测保留测量值、标准差和来源。输入中的单位须与实验声明一致。[氧空位合成示例](examples/hypothesis_arena/oxygen_vacancy.json)

报告按未被证伪的假设共有的观测比较预测，保留支持和反对证据、成对分歧及预测缺口。推荐结果考虑预测均值分歧、模型和测量误差、候选预测覆盖率及成本。近重复筛选同时检查归一化措辞、机制、反证实验和预测，并保留已识别的方向性差异。显式组合使用事前声明的权重，记录父代及共同预测范围。观测评分使用各分支的实际加权密度，证据支持或反对需要各分支一致。预测均值和方差仍用于实验推荐，均值相同而分布形状不同的实验需另行比较。

组合模型按观测逐条计算混合密度，再将对数分数相加。此计算假定观测在模型下彼此独立，允许不同观测对应不同分支。

指定 `--propose-backend claude` 等可选后端可以从研究问题与实验设计生成预测，生成用的 Git 快照只包含提案简报。观测数据进入独立的本地评分。运行结果中保留生成 Agent 的状态和本地运行 ID。

## 科研工具工厂

工具在同一个 JSON 输入和输出协议中声明接口。先登记已有脚本，或用 `tool propose MANIFEST NEED --backend claude` 交给 Agent 在独立 Git 工作树编写。生成工作树只交付已冻结的接口和空候选，验收用例由操作者独立保存。[周期配位示例](examples/tool_factory/)

```mermaid
flowchart TD
    accTitle: 科研工具的审批、发现与调用
    Draft["工具草案与 JSON Schema"] --> Test["Docker 内独立评测训练与留出用例"]
    Test -->|用例通过| Review["人工审核评价与权限"]
    Review --> Registry[("已发布版本")]
    Task["任务、输入与版本允许名单"] --> Match{"唯一匹配？"}
    Registry --> Match
    Match -->|是| Run["复验选择与版本后隔离调用"]
    Match -->|缺少匹配或并列| Report["返回发现报告"]
```

~~~sh
python -m pip install -e ".[tools]"
docker pull python:3.13-slim
python -m phyaos tool stage examples/tool_factory/manifest.json examples/tool_factory/tool.py
python -m phyaos tool evaluate DRAFT_ID examples/tool_factory/cases.json --image python:3.13-slim
python -m phyaos tool publish DRAFT_ID EVALUATION_ID --reviewer REVIEWER --permission json-stdio
python -m phyaos tool list --query coordination
python -m phyaos tool call periodic-coordination INPUT_JSON --version 1
~~~

将返回的草案 ID 和评价 ID 用于后续命令。训练和留出用例均需通过。生成和测试的候选只登记为草案，人工审核最新评价和 `json-stdio` 权限后才进入已发布目录。目录支持按工具名、描述或标签搜索，历史版本保留各自的源码、接口与验收证据。

评测和调用使用同一固定镜像 ID，容器禁网并只读运行，输入为 JSON 标准输入，结果为 JSON 标准输出。示例的结构和测试输入可从清单及用例查看。[接口清单](examples/tool_factory/manifest.json) · [独立用例](examples/tool_factory/cases.json)

需要按科研目标匹配工具时，发现命令按关键词和输入 Schema 排序，仅检索操作者明确允许的已批准版本。发现结果记录输入、源码、契约及评价摘要。并列最高的匹配会返回 `ambiguous`。调用复验所选版本与实际输入和执行载荷。

```sh
python -m phyaos tool discover "periodic coordination" INPUT_JSON --allow periodic-coordination@1 > selection.json
python -m phyaos tool invoke "periodic coordination" selection.json INPUT_JSON --allow periodic-coordination@1
```

CLI 调用会对给定任务、输入和允许名单重新匹配，并要求唯一匹配与所存选择一致。发现和调用拒绝读取会改变十进制数值的浮点字面量。MCP 客户端可用同一状态目录启动本地 stdio 服务。操作者在启动时以 `--allow NAME@VERSION` 锁定允许名单，可重复传入该选项。服务提供 `tool_discover` 与 `tool_invoke`，各接收自然语言 `task` 和经 SDK 解析的 JSON `value`。调用时服务先查找唯一匹配，未找到或并列则返回发现报告。调用日志保留在本地状态目录。

```sh
python -m pip install -e ".[tools,mcp]"
python -m phyaos.tool_mcp --state-dir .phyaos/runs --allow periodic-coordination@1
```

## 验证

~~~sh
python -m pip install -e ".[all,dev,mcp]"
python -m unittest discover -s tests -v
~~~

离线测试使用临时 Git 仓库、模拟后端和本地子进程，无需 API 密钥。支持目标为 Windows 与 Linux 上的 Python 3.11、3.12 和 3.13，较新版本状态见开发记录。

真实容器测试要求可用的 Docker 引擎和预先拉取的 Linux Python 镜像。将 `PHYAOS_DOCKER_TEST_IMAGE` 设为该镜像引用后重新运行测试。没有该变量时真实 Docker 用例会跳过。当前真实 Docker 证据来自 Ubuntu，Windows Docker 仍待验证。

早期真实只读测试覆盖 Codex CLI 0.166.0、Claude Code 2.1.314 与 Antigravity CLI 1.5.20。需各自的本地登录和宿主权限。写权限与进程回收按后端及操作系统记录。支持范围、项目许可核查及发布步骤见 [开发记录](PROJECT_STATE.md) · [发布指南](docs/RELEASE.md)。

## 开发进度

| 阶段 | 已有证据 | 待验收 |
| --- | --- | --- |
| A · 基线与发布 | `v0.2.0` 已发布，安装、跨平台 CI 和材料数据审计通过工程验收 | 真实材料数据的独立超胞留出验证 |
| B · 科研编排 | 离线工作流、规划修订、记忆审批与采集通过独立验收 | 三个真实后端的接力与跨轮预算执行 |
| C · 复现、评测与工具 | 已验收论文证据接口、PhyBench 离线对照和真实 Linux Docker 工具工作流。五篇盲测的参考侧通过独立复核 | 盲测候选执行、评分与 PhyBench 实际对照 |
| D · 控制台 | 见路线与依赖记录 | 控制台与系统端到端科研验收 |

源码开发、提交、测试范围和剩余限制集中记录于 [PROJECT_STATE.md](PROJECT_STATE.md)。
