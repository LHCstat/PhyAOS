# PhyAOS 开发记录

恢复开发时先读本文件，再读当前模块的代码和测试。每次改动更新这里的实现、决策、验证与下一步。只在仓库中保存可公开的技术信息，运行参数、原始任务和模型输出保存在本地运行目录。

## 第二轮 · 当前开发入口

第二轮依据《PhyAOS 第二轮开发总任务》执行。`main` 从第一轮终点 `phase/04-autonomy@3714ea5` 建出并推送，四个历史分支保留。当前远端默认分支是 `feat/01-agent-runtime`。默认分支切换需要用户明确授权。以下 P0–P3 编号来自第二轮，第一轮的项目编号和取舍见下方历史记录。

| 里程碑 | 项目与依赖 | 验收闸门 | 状态 |
| --- | --- | --- | --- |
| A · v0.2.0 | P0-01 安装与发布、P0-02 CI 可并行。P0-03 数据导入、特征与划分、模型对比、真实数据验证 | 新 checkout 可安装并离线验证，主线 CI 通过，真实验证缺口列入发布记录 | 工程验收通过并已发布 v0.2.0，真实科研留出有阻塞 |
| B · v0.3.0 | P1-04 编排依赖 A 的可用入口。P1-05 自动记忆和 P1-06 后端能力可先定契约，最终与编排集成 | 同一科研任务可执行、暂停和恢复，报告可追溯。三后端真实能力按实际证据逐项披露 | 离线规划交接与记忆采集通过独立验收，三后端实跑待授权 |
| C · v0.4.0 | P2-07 论文复现和 P2-09 工具发现复用 B。P2-08 独立基准框架可先定义数据契约，完整消融依赖 B 和 C | 五篇未见论文使用冻结评价，基准披露退步及成本，工具调用可追溯已批准版本和权限 | 工具工作流真实 Docker 通过，五篇盲测参考独立复核通过，候选和基准实跑待验收 |
| D · v1.0 候选 | P3-10 复用稳定 CLI 服务、持久状态和产物接口 | 控制台和 CLI 读取同一证据源，执行端到端科研验收后再判断是否达到正式发布标准 | 首版本机控制台已实现，浏览器公开算例与人工审批已验证 |

### 里程碑 D · 本地科研控制台

- P3-10 新增本机科研控制台。前端和目录服务在独立工作树开发后合入，工作流操作复用 CLI 的计划、检查点和记忆库。独立审查后补齐完整审批预览、Agent 日志、原始 JSON 解析和重试额度显示。浏览器实跑 FHS 数值复验并完成另一项人工审批。14 项控制台测试、35 项工作流回归和 7 项 HTTP 边界检查通过，已在隔离 wheel 中核对界面资源。系统级端到端科研验收继续推进。[P3-10 使用说明与验收](docs/WEB_CONSOLE.md)
- 新建任务增加单步 Codex 只读模板和本机 Git 工作树、完整提交的自动回填。浏览器验证启动目录和仓库子目录自动定位、编辑路径清除旧提交，以及 FHS 算例隐藏 Agent 许可。独立验收确认模板进入待审批，并发现相同计划更换许可时会复用旧运行。修复后独立复验覆盖活动任务和归档任务，同许可幂等、不同许可显式拒绝。验收未调用真实后端。[控制台操作](docs/WEB_CONSOLE.md)

### README 与示意图

- 更新 Windows 与 Linux 快速开始、科研规划与修订、论文证据、PhyBench 和阶段验收导航。添加架构、工作流、AutoResearch、记忆、材料数据、论文量化评估、PhyBench 和工具工厂的八张 Mermaid 图。
- 本地浏览器渲染八张图均成功，无横向裁切。独立复核了 38 个 Markdown 链接、命令及权限说明。本机跑通 FHS 简明入口、显式计划审批暂停与恢复，并确认生成 `report.md`。 [README](README.md)
- 2026-12-03 为 README 增加倒易空间主题 SVG 封面、分层 SVG 总体架构与可放大的原图链接。八张英文 Mermaid 图分别说明调度、Agent 恢复、AutoResearch、跨工作流记忆、材料留出验证、论文证据、PhyBench 与工具发现。架构按已实现的工作流路径组织，已实现能力、真实验证缺口和规划分别列明。[封面](docs/assets/cover.svg) · [总体架构](docs/assets/architecture.svg)
- 两套配色均在浏览器中渲染通过。验证了八个 Mermaid 块、两个 SVG 的 XML 和内部引用、39 个本地路径或锚点及两个外部链接。规划、调度、Agent 恢复、记忆采集、PhyBench、论文证据和工具发现的 71 项定向测试通过。按独立验收建议明确了单次 Agent 尝试与后端切换的关系，并提供窄屏可放大的架构原图。
- 按后续要求把八张 Mermaid 图全部替换为独立 SVG。流程图和记忆时序图与封面、架构图统一存放于 `docs/assets/`。独立复核后标明调度继续与归档分支、未配置留出集时直接归档，以及论文证据文件可选。十张 SVG 均通过浅色与深色浏览器渲染、文字边界及 XML 检查，README 的 47 个本地路径或锚点和两个外部链接已核验。
- 增加十张中文 SVG 至 `docs/assets/zh-CN/`，包含封面、架构和八张工作流图。README 默认加载中文版，并链接英文图集。中文图包含本地字体回退、语言标记和辅助描述。浏览器以浅色和深色模式检查逐图的文字边界，50 处 README 引用已核验。独立验收核对了中英文图的几何与术语，按反馈在记忆时序图中标出了共享授权与步骤审批。

### 里程碑 A · 任务和证据

| 任务 | 开发顺序和验收边界 | 当前状态 |
| --- | --- | --- |
| P0-01 | 单一版本来源、基本与完整安装、离线快启、架构、许可核查、Tag 和 Release 流程。独立复核干净 checkout 和构建归档 | `main` 已建立，v0.2.0 发布在 `ffc9ec0`。仓库许可待所有者决定，默认分支待授权 |
| P0-02 | 在 `round2/ci` 独立工作树开发。Windows 和 Linux × 3.11/3.12/3.13、较新 Python 试验、真实 Linux Docker、静态检查、覆盖率、独立安装。托管证据绑定提交 | `dc7806f` 托管 11/11 通过，含真实 Docker、Ruff 和 Windows 3.11 回归复跑。11 个作业内含 Ubuntu 3.14 试验 |
| P0-03 | 在 `round2/data` 独立工作树开发本地适配。随后验证相容队列、结构等价和超胞留出、基线和描述符；分别记录离线和真实验收 | 工程及合成独立验收通过。私有源已本地只读盘点，真实科研验收仍缺有依据的相容队列和超胞等价关系 |

- 现有九个模块及其 CLI 作为兼容接口。编排器通过可注册执行器复用这些入口，持久状态需保存输入、证据、预算和恢复决策。编排器规划限在执行器与权限白名单内。复现和基准保持独立评价器。
- 支持矩阵将普通离线、实际 Docker、模拟 Agent 和获授权的真实 Agent 分别记录。软件测试和真实科研结果分别验收。源数据镜像、私有元数据、缓存和派生输出留在本地管理目录。
- 重要改动先验证再交给独立子 Agent，审查问题和修复一并落盘。依赖与当前状态集中在本文件。对外用法、版本变化和架构分别见 README、CHANGELOG 和 `docs/ARCHITECTURE.md`。

#### P0-01 · 打包与发布准备

- `phyaos.__version__` 为 CLI 和 setuptools 元数据的单一版本来源。`[all]` 聚合常规 Skills、科研和工具依赖，带 Julia 初始化的 PySR 保持显式可选。`[dev]` 提供覆盖率及 Ruff。`referencing` 改为直接声明。 [PyPA 项目元数据与组合安装选项](https://packaging.python.org/en/latest/guides/writing-pyproject-toml/)
- Windows 3.13 已构建并在源码 checkout 外安装 `0.2.0.dev0` wheel，控制台、模块入口和包元数据版本一致，可导入内置 Slurm 检查器。源 checkout 的 FHS 示例通过独立数值评价。子 Agent 从 sdist 重建 wheel 后复跑 FHS 和含 Slurm 证据的归档校验，使用本机已安装的计算依赖。独立空环境能解析 `[all]`，实际下载 ASE 时网络超时，完整依赖安装留待托管 CI 验证。
- 独立审查确认 Tag 发布步骤缺少显式远端推送、sdist 缺少 README 链接的文档、许可表缺少直接开发与构建依赖。已在 `docs/RELEASE.md` 和 `MANIFEST.in` 补齐。项目历史未见自身许可声明，详细上游许可来源见 [发布指南](docs/RELEASE.md)。
- 修正后以隔离的 setuptools 84.2.1 从源码包构建 wheel，并验证 tar 归档含项目文档、示例、Schema 和 Skills。构建记录留在本地 `.phyaos/round2-pack-validation/`。打包与文档提交 `ea35c56`。
- 2026-12-02 发布 `v0.2.0`，远端 annotated Tag 解引用为 `ffc9ec061fc33b9b52532a684692a061a792706d`。正式提交的 11 个托管作业全部通过。发行附件为该次 Linux CI 实测的 wheel、源码包及 `SHA256SUMS`，已逐一核对本地与 GitHub 摘要。 [正式发布](https://github.com/LHCstat/PhyAOS/releases/tag/v0.2.0) · [正式提交 CI](https://github.com/LHCstat/PhyAOS/actions/runs/46694763666)

#### P0-02 · 持续集成

- `CI` 响应目标 `main` 的 Pull Request 和主线推送。常规矩阵覆盖 Windows 2022 和 Ubuntu 24.04 上的 Python 3.11–3.13。Python 3.14 作为独立的兼容性试验。静态作业用最早支持版本编译并运行 Ruff。打包作业用 sdist 构建 wheel，在仓库外的新虚拟环境安装并验证 FHS，上传对应制品和 SHA-256。
- 离线测试必须与四项已知真实 Docker 跳过的 ID 和原因完全一致。Linux 容器作业要求四项实际 Docker 用例完成且测试零跳过。CI 不使用真实 Agent 账户。 [GitHub Actions 的 Python 构建和测试](https://docs.github.com/en/actions/use-cases-and-examples/building-and-testing/building-and-testing-python)
- 独立 CI 分支 `round2/ci@96adba2` 整合为 `6623157`。在 Windows 3.13.0 复跑 164 项，160 项通过、4 项按预期跳过，合并子进程的分支覆盖率为 82.42%。独立子 Agent 复跑得到同样通过和跳过数，并确认仅装基础包时门禁准确拦截额外跳过。托管作业证据待回填。
- 第一次主线托管运行 `bd49318` 的 Linux 离线三版本、Linux Docker、Windows/Linux wheel 和 Ubuntu 3.14 试验均通过。Ruff 0.17.6 启用了未显式约定的风格规则并报出 130 条，其中 3 条是未使用导入。修复未用导入，并明确门禁为 Python 语法、常见代码错误及未定义/未使用名称的 `E4,E7,E9,F`。 [首轮运行](https://github.com/LHCstat/PhyAOS/actions/runs/46690706441) · [静态作业日志](https://github.com/LHCstat/PhyAOS/actions/runs/46690706441/job/142797008577)
- 第二次托管运行 `6ccbb38` 通过 9/11 个作业。Windows Python 3.11 的 `shutil.which()` 对带目录的路径不应用 PATHEXT，导致 Git 和 Agent 命令找不到。继续限制搜索到 PATH 中的绝对路径，并补上版本特异的后缀回归测试。Ruff 的剩余 E741 已通过更明确的轨道变量名修复。真实 Linux Docker 本轮 33 项通过、零跳过，两个 OS 的 wheel 均在空环境安装并通过 FHS 校验，Ubuntu 3.14 的离线 164 项中 4 项按预期跳过。 [第二轮运行](https://github.com/LHCstat/PhyAOS/actions/runs/46691415139) · [Windows 3.11 日志](https://github.com/LHCstat/PhyAOS/actions/runs/46691415139/job/142799547143) · [容器日志](https://github.com/LHCstat/PhyAOS/actions/runs/46691415139/job/142799547526) · [Python 可执行文件查找](https://docs.python.org/3/library/shutil.html#shutil.which)
- `e9cf1b2` 修正后，`dc7806f` 的托管 11 个作业全部通过。Windows 3.11 Git 路径回归、Ruff 及两个 OS 上的内置 Wannier 检查器均得到实跑确认。 [第三轮运行](https://github.com/LHCstat/PhyAOS/actions/runs/46693338285) · [Windows 3.11 通过日志](https://github.com/LHCstat/PhyAOS/actions/runs/46693338285/job/142806448925)

#### P0-03 · 材料数据与物理模型

- `materials-import` 读取显式本地清单，记录源文件 SHA-256、原始能量口径、输入设置、结构、收敛及磁矩证据，复用 ASE 和已有 Wannier90 数学检查。仅在一个计算相容的队列能按独立超胞族拆分时生成 `discover` 数据。鉴别 Wannier 轨道和自旋、计算可比的电子描述符需要外部证据。 [材料导入契约](docs/MATERIALS_DATA.md) · [ASE VASP 接口](https://docs.ase-lib.org/_modules/ase/io/vasp.html) · [VASP OUTCAR](https://vasp.at/wiki/OUTCAR) · [Wannier90 输出规范](https://wannier90.readthedocs.io/en/latest/user_guide/wannier90/files/)
- 独立初审复现截断或串接 OUTCAR 误判、声明文件缺失仍入列、母晶格不一致、幺模换基泄漏以及候选阶段混用。修复将能量绑定到单次终止记录、检查声明文件和母晶格度量、阻止组间平移与幺模换基等价，以及据声明阶段约束候选。母相空间群或跨规模等价仍需经核验的轨道标签。导入分支的两个实现提交整合为 `1b687b1`、`698a225`。
- `discover` 单独报告截距、距离和局部 Ni–O 结构基线。簇展开使用按固定母相定义并预先冻结的相关量。保留选模过程、逐训练折误差范围、独立留出误差和候选预测分歧。数据来源区分 `synthetic`、`real` 和 `unverified`。训练折范围表示观测波动；真实泛化与物理因果需要额外证据。 [icet 工作流](https://icet.materialsmodeling.org/get_started/workflow.html) · [按组交叉验证](https://scikit-learn.org/stable/modules/cross_validation.html)
- 按任务指定的私有来源在本机只读核对锁定快照。结构、弛豫结构、输入和能量表可解析，OSZICAR 中发现非最终 SCF 步的超大指数值。修正后所有检测到的 OSZICAR 均提取到有限的最终 SCF 差值。原始文件和盘点证据保存在本地忽略目录，未向公开仓库提交。还缺足以确认整批计算设置、负 EDIFFG 对应最终力、统一能量参照及母相占位等价关系的资料。未用该批数据训练模型，也没有真实 La₃Ni₂O₇ 独立留出成绩。
- 独立复测通过 14 项材料导入、27 项物理发现与模型、3 项材料技能及仓库外安装的 Wannier 检查器。复测发现截断的 OSZICAR 离子步可能被误忽略，已补前缀检查和两个合成反例，子 Agent 独立复跑通过。

### 里程碑 B · 首批集成

- 2026-12-03 接续验收报告，优先使用获授权的本机 Claude Code 和 Antigravity 做公开 FHS 接力预试验。FHS 归档独立通过 37 项数值检查，Claude 一次只读调用结果一致。旧自动采集在返回单个 JSON 对象时拒绝写入，经人工复核将一条公开事实登记为项目记忆，并核对后续冻结快照与提示的来源。Antigravity 已启动，因本机账户待登录退出。已修复单对象采集，离线回放真实归档经审批后写入，无额外 Claude 调用。独立验收复跑 19 项记忆和 Agent 工作流测试。 [验收与配对设计](docs/VALIDATION.md)
- 2026-12-04 使用已审批的采集回放条目复跑真实 Antigravity 接收。提供的冻结记忆只含一条公共 FHS 观测，接收回复的七个字段全部与独立参考一致。未追加 Claude 调用。该次验收覆盖真实双后端与回放采集，持续实时采集、第三个 CLI 和受控对照仍待验证。 [真实接收端复验](docs/VALIDATION.md#真实接收端复验--2026-12-04)
- `da48b57`、`ee6a68a` 加入持久化规划会话，由冻结期限与累计轮数计算下一轮可用分配。按独立审查修正证据检查跨截止线、最大合法请求回执重开和畸形账本诊断。公开 FHS 本地实跑两轮均通过独立归档校验，重提不重复记账，第二轮停止在 `satisfied`。这项会话预算用于规划交接，仍需分别控制各轮执行和账户成本。 [多轮规划预算](docs/RESEARCH_PLANNING.md#持久化多轮规划预算)

- P1-04 的计划校验和离线调度整合为 `59e35fd`、`01a7b92`。`f8785a0` 加入 FHS 2005 中英文单行规划。独立验收验证并行、失败重试、中断恢复、总时限、审批、真实离线 FHS 数值计算与归档独立评价。已修复步骤目录冲突、跨期限审批、归档文件篡改与单独替换运行 ID。显式计划可复用本地记忆、现有 Runtime 记录、Skill 证据和已发布工具。任意目标规划、动态迭代与有预算的 Agent 实际执行仍待集成。 [工作流文档](docs/RESEARCH_WORKFLOW.md) · [Python DAG 工具](https://docs.python.org/3/library/graphlib.html)
- P1-05 的共享记忆整合为 `eea1442`、`2f4ae10` 和 `e634d55`。工作流自动保存相关项目上下文和带运行来源的结果摘要。独立验收验证 SQLite v1 迁移、项目隔离、失败事务回滚、到期边界、未核实事实与 Windows MCP SDK 2.3.0 实际 stdio。三种真实 Agent 的连续协作仍待取得运行授权与证据。 [共享记忆文档](docs/MEMORY_SERVICE.md) · [SQLite 事务](https://www.sqlite.org/lang_transaction.html) · [MCP 规范](https://modelcontextprotocol.io/specification/latest)
- P1-06 的能力登记与离线诊断整合为 `d580f7c`、`01b1353` 和 `0b33f72`。路由复用有序候选与能力过滤，独立审查验证离线诊断零后端启动和布尔授权边界。三个 CLI 的历史只读成功记录与本次离线证据分开标注。新的真实账户端到端矩阵待获授权运行。 [后端能力文档](docs/BACKEND_CAPABILITIES.md)
- 当前源码版本 `0.3.0.dev0`。在 Windows 3.13 本地执行整套离线验证，共 234 项，230 项通过，4 项真实 Docker 测试按预期跳过。MCP stdio 测试在该套件实跑通过。提交 `787f3c6` 的 11 项主线 CI 作业全部成功，包括 Linux 实际 Docker、Windows/Linux 安装、六组官方支持的 Python 测试矩阵以及 Linux Python 3.14 试验。 [本次主线 CI](https://github.com/LHCstat/PhyAOS/actions/runs/46817823583)
- 独立集成复验通过自然语言 FHS、显式审批恢复、归档运行 ID 验证和跨项目记忆拦截。工具集成模拟验证了取消传播和日志归档。对带超时原因的容器执行器错误，`787f3c6` 明确记录 `timed_out`。 [工作流文档](docs/RESEARCH_WORKFLOW.md)
- `798dda4` 接入材料检查和 AutoResearch 的独立评分。独立验证 Slurm、Wannier90、审批、固定镜像、留出标签隔离、输入与日志哈希。主线 CI 全部通过，Linux Docker 实测验证候选与评分器各用一个受限容器，并在评分后清理容器。 [主线实测](https://github.com/LHCstat/PhyAOS/actions/runs/46873591217)
- `a1358cd`、`5fb6daf` 接入有审批和持久化调用额度的 `agent-run`。独立审查发现审批文件路径及跨临时目录的重复调用问题，已修复。Windows 53 项科研工作流测试通过，两个独立进程在额度为 1 时只启动并登记一次模拟调用。Windows 沙盒对重解析点的路径使用重定向模拟验证。`9430858` 在公开 CI 的 11 项作业全部通过。 [主线 CI](https://github.com/LHCstat/PhyAOS/actions/runs/46875479451)
- `7c65610` 增加明确失败后的有序后端切换。新审批冻结可切换顺序，旧审批仍按原记录的单一后端恢复。18 项专项和四组独立模拟覆盖额度、固定后端和超时后恢复。真实 Agent 端到端、一般目标规划和动态迭代仍待验收。
- `025d2fd` 加入一般科研目标的离线规划交接。请求冻结操作者允许的动作、项目和全局预算，候选方案通过内容与审批校验后才可交给现有调度器。CLI 使用独立保存的请求摘要收方案，并使用独立保存的计划摘要执行。独立验收确认损失精度或超限的预算和过深 JSON 均在执行前拒绝。与工具工作流合并后 68 项科研工作流测试通过。真实规划调用和动态迭代仍待验收。 [规划交接](docs/RESEARCH_PLANNING.md)
- `154c2c8`、`ded13d2` 加入基于独立评价的下一轮规划交接。`research-plan revise` 核对已有请求和原始采用记录、评价文件各自的独立摘要。独立复核发现仅核对计划内容可重新配对已采用的计划与另一份范围更大的请求，现从完整采用记录的原始字节核对关联。需修订且有剩余分配时，新请求沿用项目、动作范围及并行上限，并采用上轮和剩余分配中的较小时间上限。评价已达标或额度耗尽时结束本次交接。剩余时间与轮次由操作者提供，真实后端调用和跨轮预算执行仍待验收。 [修订交接](docs/RESEARCH_PLANNING.md#依据独立评价发起下一轮)
- 该交接通过 15 项规划测试和 8 项独立 CLI 探针。验收覆盖采用记录重新配对、原始文件仅修改换行、评价属于另一份计划、范围及时间上限、两类结束条件，以及用新请求完成一次本地合成工作流。`aad904c` 的本机 83 项科研工作流测试和 11 个托管作业全部通过。 [修订交接 CI](https://github.com/LHCstat/PhyAOS/actions/runs/47037468088)
- `8cf4f2f`、`2cf726c` 加入 `memory-capture`。步骤先展示待批候选，项目与来源由本地工作流生成。独立审查发现重算检查点摘要可使伪造内容引用原归档。修复后审批前检查实际 Agent 归档字节与输出语义摘要。修改检查点或删去归档绑定都会拒绝审批。隔离分支的 75 项工作流、20 项记忆测试和模拟接力通过，后续同项目 Agent 仅取得批准的候选，事实保留未核验标记。已在本机确认三个 CLI 可执行文件均可定位，真实运行仍待授权。 [审批并保存项目记忆](docs/RESEARCH_WORKFLOW.md#审批并保存项目记忆)

### 里程碑 C · 离线组件

- P2-07 在 `1e0282d` 冻结 DOI、arXiv、HTTPS 定位符和本地论文、补充材料、数据及代码目录的 SHA-256 清单。独立复验覆盖错误独立摘要、文件变更、目录变化、格式与路径越界。`paper freeze` 与 `paper verify` 使清单可从终端持久化和复查。 [来源清单](docs/PAPER_INTAKE.md)
- P2-08 在 `682da7b`、`22b3229` 实现 PhyBench 离线配对汇总。审查发现预算缺测会污染主要质量差值，已把预算完整验证后的结果用于主要配对，并保留原始完成、失败、缺失、已知和未知费用。`bench freeze` 与 `bench compare` 端到端复跑通过。合成结果仅用于软件验收，实际重复和消融仍待运行。 [基准契约](docs/PHYBENCH.md)
- P2-08 在 `01f2899` 接入独立清单摘要保护下的配对派发与评分端复验。独立复跑包含 13 项 PhyBench 测试和额外九个配对请求。候选请求按组、任务、种子冻结模型版本、权限、预算和输入。独立评分端验证原派发绑定后取用评分规则。真实执行证据及账户预算由调度方和评分端核对。 [派发与评分](docs/PHYBENCH.md#派发与独立评分)
- `99b22c4` 的 PhyBench 派发 CLI 通过独立验收，四个命令共 13 项测试通过。复查覆盖独立保存的清单摘要、规则隔离、重复键及非零成本不能下溢为零。主线 CI 的 11 个作业通过，含论文提取、量化评价、固定版本工具的实际 Linux Docker CLI 调用，以及 Windows/Linux 安装。 [主线 CI](https://github.com/LHCstat/PhyAOS/actions/runs/46939345342) · [Docker 作业](https://github.com/LHCstat/PhyAOS/actions/runs/46939345342/job/143669362797)
- `819731f` 加入评分观察记录与原始文件绑定。`bench record` 验证外部清单摘要与实际派发，生成现有比较器可读取的数据行，并从原文件字节计算证据摘要。19 项专项测试通过。独立复验覆盖篡改绑定、原始字节、无效 Unicode、1 MiB 上限和缺测费用与零费用的区分。实际评分内容由独立评分器核验。 [评分记录](docs/PHYBENCH.md#结果记录)
- `a350dbc` 的 11 项主线 CI 作业通过，覆盖论文来源与 PhyBench 命令及后端切换，包括真实 Linux Docker 和 Windows/Linux 安装。 [主线 CI](https://github.com/LHCstat/PhyAOS/actions/runs/46890467923)
- P2-07 的文本提取和定量评价分开验收。先用冻结清单复查 PDF 和 UTF-8 文本，并测试坏文件与有效文件混合的情况。随后以独立保存的评价摘要绑定数值目标、单位和容差。合成测试只证明接口与评价规则，论文结论需实际候选和独立证据。
- `7c5f21f` 和 `209a1fb` 加入本地全文提取并修复畸形 PDF 页树中断整批的问题。独立验收用真实 pypdf 6.18.1 复查有效页码、继承字体、压缩流数组、图像型 PDF 和坏文件后继续提取。图像型页面保留为无文本页，尚未接入 OCR。此处验证页树及提取行为。
- `d5655ab` 加入纸面指标量化评价。独立复验包括 13,924 组数值误差对照和 64 种必选与可选指标状态组合。CLI 拒绝会改变十进制值的浮点字面量，避免 `1e-400` 被当成零满足零容差。Windows 25 项论文专项通过，包括本地证据、评分标准冻结和命令行评价。计划、科研计算及五篇未见论文的独立评价仍待运行。 [来源清单](docs/PAPER_INTAKE.md) · [量化评价](docs/PAPER_EVALUATION.md)
- `5d41944` 将结构化科研主张和所选复现目标绑定到原文。`paper freeze-claims` 使用独立来源摘要，保留文档字节、PDF 物理页、提取文本摘要、Unicode 偏移及提取器版本。独立验收确认修改 BOM 或换行后即使提取文本相同也拒绝旧摘要，并拒绝伪造的已验证状态。Windows 30 项论文测试通过。主张的状态固定为拟议，语义与科研结果需要独立评价。 [主张与复现目标](docs/PAPER_CLAIMS.md)
- `b52f515` 加入本地测量文件验真，`paper assess --evidence-root` 要求实际文件字节与申报 SHA-256 一致，也核对可选指标和资源受限记录。独立复验覆盖缺失、修改、重解析路径模拟、同一摘要复用及原报告兼容，34 项论文测试通过。本机沙盒禁止创建原生符号链接及目录联接。评分方负责测量数值的独立来源验证。 [测量证据](docs/PAPER_EVALUATION.md#本地证据字节核验)
- 在 `8451caf` 上复跑 Windows 离线全套，共 309 项，304 项通过，5 项真实 Docker 测试按预期跳过。本机 MCP stdio 和 GitHub 的 11 项主线作业均通过。 [主线 CI](https://github.com/LHCstat/PhyAOS/actions/runs/46948236823)
- FHS 2005 已知论文的 arXiv v2 公共 PDF 本地回归通过。pypdf 6.18.1 提取 4 个物理页且每页有文本，来源校验与第一页主张绑定使用实际文档字节，SHA-256 为 `47fd5a5303a8510359015e367e364ddf6aae0b4e62f2651c783515c8c2143d4e`。下载文件、全文和摘录保存在忽略目录。已知论文用于验证资料管线，在五篇未见论文盲测之外。 [FHS 2005 arXiv v2](https://arxiv.org/abs/cond-mat/0503172v2)
- 独立策展已冻结 5 篇此前未纳入项目的公开论文，覆盖量子信息、平衡统计力学、数值哈密顿动力学、一维拓扑动力学和计算材料。全部为版本化原始 PDF，合计 69 页可提取。候选包、评估侧持有的留出问题和源字节收据分开放在忽略目录。独立验收复跑了 16 组参考结果、41 项交叉校验与 12 项必评指标，核对 15 个参考值、评分标准与其摘要文件的输出字节一致。复核了候选包与留出题的分离。候选尚未运行，尚无复现评分。项目记录可验证资料划分，无法判断模型训练时是否读过公开论文。
- P2-09 的接入顺序为修复已发布载荷复验、测试 `tool discover` 和 `tool invoke`、接通本地 stdio MCP，最后在托管 Docker 中复跑已发布的周期配位工具。CLI 使用所存发现记录，MCP 由操作者在服务启动时冻结允许名单，由服务在请求内完成匹配与调用。歧义时返回匹配结果并保留容器关闭状态。
- `54cfa3a` 对限定版本按关键词和输入模式匹配。`b6b8a92` 修复登记摘要与实际载荷之间的缺口，复核通过源码、清单和单次读取。`695bfff` 的独立验收确认留出失败、缺失和无效审核者会在执行前拦截。CLI 会重新检索并要求唯一选择与所存记录一致，拒绝伪造选择和导致精度丢失的输入字面量。Windows 的 MCP SDK 2.3.0 stdio 实测限定目录可见性与并列拒绝，MCP 数值由 SDK 预先解析。正向调用复用同一个经过复验的运行入口。真实 Docker 中的 CLI 调用由主线 CI 运行。 [工具入口](README.md#科研工具工厂)
- 工作流接入 `05bb87f` 使用 `tool-discover` 输出和显式审批的 `tool-invoke` 步。调用前重新检查当前唯一匹配、批准摘要和实际载荷。独立验收通过 40 项相关测试，复验包括发生新并列后拒绝旧记录、超时与取消、工具日志摘要和恢复时拒绝篡改。工作流 JSON 也拒绝会改变十进制值的浮点字面量，避免旧审批被另一个科学输入复用。 [工具工作流](docs/RESEARCH_WORKFLOW.md#发现并调用已发布的工具)
- `65cb8e1` 的托管 Linux Docker 验证通过，已批准的周期配位工具分别经 CLI 和科研工作流真实执行并归档。Ubuntu 3.12、3.13 和试验 3.14 上，过深方案被拒绝但返回的错误信息与 Windows 不同，导致精确断言失败。`802eb52` 将 CLI 统一到显式的 32 层计划限制，保存的采用记录额外计一层外包装。后续修复让规划 CLI 使用与摘要相同的紧凑序列化。独立复验在 Windows 成功执行了恰好 1 MiB 的采用记录，增加两字节时拒绝保存。 [真实 Docker](https://github.com/LHCstat/PhyAOS/actions/runs/46951797802/job/143714888212)
- `802eb52` 和 `8086c79` 均通过全部 11 个托管作业。修复分别覆盖 Ubuntu 与 Windows 的计划深度边界和紧凑序列化的字节边界。 [深度修复 CI](https://github.com/LHCstat/PhyAOS/actions/runs/46954672690) · [字节修复 CI](https://github.com/LHCstat/PhyAOS/actions/runs/46992433559)
- `4c26e31` 的 11 个托管作业通过，验证已审批的项目记忆采集及 PhyBench 评分记录入口。 [主线 CI](https://github.com/LHCstat/PhyAOS/actions/runs/47002178304)
- 同一批本机 Windows 全套 337 项中的一个工作流测试在 `Path.replace` 抛出 WinError 5。用只读句柄占用现有 `state.json` 可复现同样的替换失败。修复仅对 Windows 短暂拒绝访问、共享或锁冲突等待并尝试原子替换，总等待上限约 0.31 秒。持续失败仍保留旧记录并报错。托管 Windows 三版本未出现该错误。
- `afd3c78` 的本机 Windows 全套 342 项完成，337 项通过，5 项真实 Docker 跳过。托管 Windows 的三个版本均拒绝了测试使用的有效证据目录，触发位置为规范化前后的路径字符串比较。修复在拒绝路径重解析点之后验证目录文件系统身份，以接受同一目录的别名，继续拒绝不同目录。Linux Docker 作业通过。 [托管运行](https://github.com/LHCstat/PhyAOS/actions/runs/47009785443)
- `20096e4` 通过 11 个托管作业，包含三个此前失败的 Windows 版本。本机也使用 Windows API 取得真实 NTFS 短路径，读取同一目录的原始字节并完成 SHA-256 核验。 [跨平台复验](https://github.com/LHCstat/PhyAOS/actions/runs/47036146795)
- 五篇参考对照经独立验收也通过真实本地文件核验。已复制受控参考证据并对 12 个指标检验 SHA-256，全部可重读，五次有意改变字节均被拒绝。通过的数据来自参考侧。候选运行、真实 Agent 接力和 PhyBench 实际对照实验仍待验收。

## 第一轮 · 阶段与范围

用户确认按原文划分的四个阶段推进。阶段内按原顺序做保留的项目，完成当前阶段的验收后再进入下一阶段。

每个项目实现后安排独立子 Agent 验收。必要时可另派子 Agent 实现可并行且边界明确的任务。验收以可复现结果为准，分别记录已验收范围、环境缺口和后续修正。

| 阶段 | 范围 | 进度 |
| --- | --- | --- |
| 第一阶段 · 打通基础设施 | 01 统一 Agent 调度 → 05 个人 Agent 基准平台（不做）→ 07 跨 Agent 轨迹与回放（暂缓） | 保留范围已验收 |
| 第二阶段 · 实现 AI 自我增强 | 02 通用 AutoResearch → 03 自进化 Skills → 04 持久化记忆 | 三项独立验收通过 |
| 第三阶段 · 接入实际科研 | 14 计算材料学技能库 → 15 HPC 执行引擎（不做）→ 17 科研错误审计（不做）→ 13 自动发现物理规律 → 16 材料构型主动搜索（不做） | 14 与 13 独立验收通过 |
| 第四阶段 · 探索自主科研 | 08 百 Agent 集群（不做）→ 09 AI 科学家 → 10 假设竞争 → 20 工具工厂 | 09 首篇论文复现、10 和 20 均通过独立验收 |

06、11、12、18、19 列在原文的项目清单，四阶段开发路线没有为这些项目排期。模块功能测试和单次运行诊断仍用于验收。

仓库是 `LHCstat/PhyAOS`，初检无提交。01 提交为 `29bee93`。远端第一次接收分支后自动将 `feat/01-agent-runtime` 设为默认分支。第二阶段在继承 01 的 `phase/02-self-improvement` 分支开发，同一阶段按模块提交。真实账户验证和离线测试分别记录。

## 第一阶段 · 01 统一 Agent 调度

首个可运行版本已通过 Windows 验证。Python CLI 支持 run、show 和 retry，供下一步 AutoResearch 调用。入口在 phyaos/__main__.py。

- 输入为 UTF-8 Markdown。后端、权限、超时由操作者提供。运行时固定 Git 基线，记录版本化任务、结果和必要诊断。任务内容通过标准输入交给 Agent。
- 选择直接调用厂商 CLI，先把运行器和输入输出约定跑通。ACP 提供会话、文件工具与权限协商，未来可作为另一种适配器；首阶段无需承担其双向会话生命周期。
- 每次运行从已提交的 Git 版本创建 detached worktree。原文件改动保留在原 checkout，执行产物保留在本次 worktree。运行器清除工作区相关的 Git 环境覆盖并禁用 replace refs，确保记录的哈希对应实际内容。Git worktree 共享对象库和 refs，访问权限由后端和宿主负责。
- 默认只读，`workspace-write` 必须显式启用。统一预算采用运行时限；Claude 有额外回合限制，平台费用由账号处理。
- `retry` 从原任务和原 Git 版本创建独立的新尝试，保留来源 ID。先实现可重试执行，后端会话和模型中间状态属于更深的恢复能力。
- 任务与结果契约见 schemas/run-v1.schema.json。运行文件按 ID 保存，结果使用原子替换。提供商原始输出保存在本次本地运行目录，跨后端回放等 07 功能暂缓。
- Windows 的长任务写入满管道会挡住超时，由独立线程负责写入。后端退出可能遗留子进程，Windows 启动前使用 Job Object，POSIX 清理同一进程组。程序查找逐个检查 PATH 上的绝对目录。模型输出中的非有限数字会被拒绝，保证状态文件为有效 JSON。

### 技术资料

- 本机 `codex exec --help` 核对了 stdin、JSONL 和沙箱。Claude Code 官方 CLI 文档及本机帮助核对了非交互 JSON、`--restricted` 和权限模式。[Codex CLI](https://developers.openai.com/codex/cli/reference/) · [Claude Code CLI](https://code.claude.com/docs/en/cli-reference)
- Antigravity 官方文档给出流式标准输入、终止事件和权限模式。用官方发布清单的 SHA-512 核验 Windows CLI，将二进制留在本地忽略目录，只在验证进程的 PATH 中启用。[Antigravity headless](https://antigravity.google/docs/cli/headless/) · [Antigravity CLI](https://antigravity.google/docs/cli/reference/) · [Windows Job Objects](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects)

### 验证记录（2026-11-30）

- Windows、Python 3.13 和 Git 2.45.1 下，python -m unittest discover -s tests -v 通过 12 项。涵盖原生输出解析、严格 JSON、真实 Git 隔离、失败重试、Git replace refs、Windows 超时及后台进程回收。
- 三个真实登录后端均运行同一份 examples/smoke.md。Codex CLI 0.166.0、Claude Code 2.1.314、Antigravity CLI 1.5.20 均以 0 退出，统一结果为 succeeded，去掉结尾换行后均返回 PHY-AOS-OK。原始记录留在本地 .phyaos/auth-smoke/。
- 三后端实跑采用临时 Git checkout 和只读模式。第二阶段示例另验证了 Claude 的工作区写入，Codex 和 Antigravity 写入及 POSIX 信号路径待验证。预算当前为墙钟超时，Claude 另外设有回合数上限。
- 独立代码审查复现了 Windows PATH 优先级、Git 内容替换、后台进程和非标准 JSON 问题，相关回归用例均已通过。
- 独立验收子 Agent 复跑 13 项专项测试全通过，并核实三个真实后端使用同一 Git 基线，退出码均为 0且响应一致。Codex、Antigravity 的真实写权限和项目 01 的 POSIX 后台回收仍没有独立验收记录。

## 第二阶段 · 02 通用 AutoResearch

单文件实验循环 `phyaos optimize` 已通过第二阶段独立验收。

- AutoResearch 的 train.py 在固定训练时限后调用 prepare.py 的样本外 BPB 评价。PhyAOS 借鉴固定预算、独立评分及保留最佳版本的循环，用 JSON 进程协议接入实验与评分脚本。OpenEvolve 的控制器管理候选总体、并行 worker 和评价器，留作扩展到并行或进化搜索时参考。[原项目实验流程](https://github.com/karpathy/autoresearch/blob/master/program.md) · [原项目评价函数](https://github.com/karpathy/autoresearch/blob/master/prepare.py#L312) · [OpenEvolve 控制器](https://github.com/algorithmicsuperintelligence/openevolve/blob/main/openevolve/controller.py)
- 候选仓库只含从指定 Git 提交提取的实验源码。每轮使用 01 的 Runtime 建 worktree，继承最佳训练版本，接收近期训练反馈。评分程序和输入在运行前读取，独立进程消费固定输入、预测和墙钟用时。候选字节通过 Git blob 保持原样，避免本机 Git 属性将评分版本和追踪版本变成不同内容。
- 每轮记录尝试、Agent 运行 ID、分数、选择决定和源码哈希。评价失败或分数退步时保留上次最佳训练版本。搜索结束后比较入选版和原始版的留出分数，入选版退步或无法评分则回退到原始版。留出结果只出现在最终报告，不进入模型反馈。
- 超时限制同时作用于 Git、后端和评分步骤。Windows 下共享标准运行目录，避免深层嵌套 worktree 引发 Git 路径长度错误。每次报告持久化备选源码与输入摘要；用户源仓库只读。
- 真实 Claude 在临时 worktree 生成了二次函数候选。检查代码后，用本地 02 流程回放实际候选，训练绝对误差总和由 40 降到 0，留出绝对误差总和由 506 降到 0。生成与评分是两个步骤，原始记录保存在忽略的 .phyaos/auth-smoke/ 和 .phyaos/replayed-lab/。
- 2026-11-30 在 Windows 上运行 python -m unittest discover -s tests -v，共 19 项通过。覆盖候选受理、退步与失败回退、留出集评分失败、Git 版本字节一致性、缺少后端和共享时限。Python wheel 已成功构建。
- 可信本地模式要求显式授权，候选和评价器使用宿主进程权限。留出输入不随任务提交，Agent 进程的文件访问边界取决于后端沙箱。
- 已加入批次并行和可重复配置的次指标约束。同批按主分数确定唯一赢家，平分取候选编号较小者，仅协调进程更新 Git。次指标分别对照训练和留出集上的原始版本。互斥地选择可信本地执行或 Docker。
- Docker 路径固定本地 Linux 镜像 ID，候选和评分分别在无网络、无宿主目录挂载的受限容器中执行。载荷经标准输入进入容器临时目录， stdout 和 stderr 各限制 5 MiB，正常、超时及异常路径均尝试清理。未确认创建结果时按容器名重试清理并记录异常。安装的 Docker 引擎是实际验收的外部依赖。[Docker 创建](https://docs.docker.com/reference/cli/docker/container/create/) · [Docker 启动](https://docs.docker.com/reference/cli/docker/container/start/)
- 独立审查后调整了并行异常处理、Git 提交边界和 Docker 标准输入。异常批次保留已返回的结果且不晋升候选。Git 先生成提交再按原基线比较并更新引用，客户端超时后按实际引用核对。容器内的脚本和 fd 0 与本地协议一致。
- 三个示例均由真实 Claude 生成候选，再在源码审核后回放完整评分流程。信号去噪的训练绝对误差从 118 降到 0，留出误差从 120 降到 0。图最短路的训练和留出错误数均由 2 降到 0。生成和评分分开执行，本机没有 Docker、Podman 或 WSL 发行版，容器验证目前覆盖命令、载荷、清理模拟与本地子进程。两个新增示例的本地原始记录在 .phyaos/demo-proposals/ 和 .phyaos/demo-replays/。
- 2026-11-30 的扩展验证包含 28 项通过、1 项真实 Docker 用例跳过。随后单独通过了 Git 引用更新已生效但客户端超时的回归用例。
- 独立子 Agent 复核了三份真实 Claude 候选和回放产物的 SHA-256，确认逐份一致，复跑 02 专项测试 15 项通过、真实 Docker 用例跳过。第一次托管 Linux 运行发现，Docker 对无卷声明镜像的 Volumes 为 null，原 Go 模板的 len 调用报错。已改读 image inspect 的原生 JSON，补了 null、字段缺失和拒绝声明卷的回归用例。[第一次 Docker 运行](https://github.com/LHCstat/PhyAOS/actions/runs/46406447004)
- 最终独立验收通过。Ubuntu 24.04 和 Docker 28.0.4 上的执行器测试共 8 项，全部通过且零跳过。两项真机验证分别确认候选和评分使用两个独立受限容器，以及已启动程序在超时后被清理。Windows Docker 和真实模型直接接 Docker 的连续实验尚未实测。[通过日志](https://github.com/LHCstat/PhyAOS/actions/runs/46407065127/job/141808051314)

## 接续位置

- 原路线保留的九项均已通过各自的独立验收。第三阶段分支为 `phase/03-research`，第四阶段及其累积实现为 `phase/04-autonomy`。各项目的已测范围和环境限制见相应记录。
- 02 可在具备本地镜像的 Linux Docker 环境用 PHYAOS_DOCKER_TEST_IMAGE 启用真实容器用例。04 已验证 Claude Code CLI 到 Codex 托管子 Agent 的真实接力，Codex CLI 接收端的上次尝试仍为超时。

第二阶段收尾时，Windows 全量回归共执行 52 项，50 项通过。两项本机跳过的真实 Docker 用例均在托管 Linux 独立验收中通过。第二阶段分支已推送至 `a66b475`。[第二阶段分支](https://github.com/LHCstat/PhyAOS/tree/phase/02-self-improvement)

## 第二阶段 · 03 自进化 Skills

首版实现以四条 CLI 命令组成闭环。使用 Agent Skills 的 YAML 前置区与 Markdown 正文，经安全解析验证名称和描述。用过去失败生成候选、由独立反馈筛选的做法参考 GEPA 的反思循环。[Agent Skills 规范](https://agentskills.io/specification) · [GEPA 执行器](https://github.com/gepa-ai/gepa/blob/main/src/gepa/core/engine.py)

- capture 将脱敏失败证据按 Skill 名称和内容哈希存到本地；相同案例幂等返回。propose 只在私有 Git 快照上改动 SKILL.md，保留原文、候选、Agent 反思和运行 ID。
- evaluate 让独立评价脚本对原文和候选分别运行训练及留出用例，保存每个用例的布尔结果。两个集合不能重叠，拒绝重复 JSON 键。候选至少修复一个训练用例，保留所有已通过用例，并通过全部 required 用例。
- publish 需要显式记录审核人并指定通过的评价。不同状态目录中的 PhyAOS 发布按规范化目标路径互斥。发布前比对原始哈希，再原子替换目标 SKILL.md。先落盘审核凭据，所以替换后写回失败可保留原审核信息并恢复。
- VASP 样例使用规则评价。真实 Claude 的首个草案在最初规则下过关，但审阅确认它把 EDIFFG 错用到分子动力学。根据 VASP 官方文档加入必须通过的留出用例，第一份草案被阻止发布。捕获第二条失败证据再生成后，训练规则由 1/2 提升到 2/2，留出规则由 2/3 提升到 3/3。修订只发布到 .phyaos 下的临时副本，原始示例文件的哈希保持一致。[VASP EDIFF](https://vasp.at/wiki/EDIFF) · [VASP EDIFFG](https://vasp.at/wiki/EDIFFG) · [VASP IBRION](https://vasp.at/wiki/IBRION)
- 实际 Agent 草案、规则评价和发布回执保存在 .phyaos/skill-evolution-demo-state/skills/。目前验证的是指定规则和审批流程，可另接独立 Agent 或领域测试评估真实任务表现。
- 2026-11-30 的全量验证共执行 37 项，其中 36 项通过、真实 Docker 用例跳过。Skill 案例覆盖必过用例、重复 JSON 键、目标路径锁、外部编辑冲突和发布回执中断恢复。Python wheel 构建成功。
- 独立子 Agent 复跑归档样例并发现，同一草案后来因新留出用例不合格后，旧的合格评价 ID 仍能发布。已加入反例，发布以同一草案和哈希的最新完成结论为准。评价落盘与发布按草案加锁，已经替换文件的未完成回执仍可恢复。
- 修正后，验收子 Agent 复跑 8 项专项测试全通过。另用临时副本核实，替换前的新拒绝会阻止发布，替换完成后的回执恢复保留原审核人和时间，且不会再写目标文件。

## 第二阶段 · 04 持久化记忆

已实现 phyaos memory record、search、history、resolve 和 handoff。以按项目隔离的 SQLite 记录为存储，保存任务状态、事实、决策、过程和经验的来源与版本。

- 同一项目、类别和键下，新增不同正文后保留当前候选用于复核。以前解决过并归档的版本仍可追溯。相同正文可以追加来源。人工选择记录 ID 后保存解决原因，读历史时通过同一 SQLite 快照读取版本和事件。
- 搜索支持 FTS5、中文短语匹配和同一项目及同一模型下的余弦排序。向量由调用方提供，数据库不依赖特定嵌入服务。[SQLite FTS5](https://sqlite.org/fts5.html)
- Markdown 交接优先保留冲突、待办和决策。字符预算不足时尽量保留冲突组的记录 ID 和来源，精确保留文件路径内部空格。验证使用真实 Runtime 的本地子进程分别模拟 Codex 和 Claude 格式，新会话只收到交接 Markdown，能计算合成样例的平均值。
- 真实 Claude 实跑筛选合成数据，保留 A、C、D 的偏移 −2.5、−1.5、4.0 meV。通过 memory record 写入带运行 ID 的来源，再导出 739 字符的交接文件 .phyaos/memory-handoff-demo/handoff.md。Codex 在空仓库接收该文件时请求超时。另一次 Antigravity 尝试提示需要登录。期望结果为保留 3 项，算术平均值 0 meV，已由本地端到端测试复核。
- Windows 上的 SQLite 3.45.3 支持 FTS5。本轮全量测试执行 49 项，48 项通过、真实 Docker 用例跳过。检查了来源合并、中文检索、向量模型项目隔离、坏向量事务回滚、并发历史快照及交接预算。
- 独立子 Agent 复跑 04 的 12 项专项测试并通过。随后由无前序上下文的 Codex 托管子 Agent 仅读取导出的 739 字符 Markdown，返回 A、C、D 共 3 项、均值 0 meV。另一子 Agent 复核了 Claude 来源、SQLite、文件 SHA-256 和接收回执。原始证据在 .phyaos/memory-handoff-demo/hosted-receiver-receipt.json。

## 第三阶段 · 14 计算材料学技能库

第三阶段分支为 phase/03-research。需求以原提案的 11 个计算材料 Skill 为范围。先为 VASP+U、氧空位、Wannier90 明确读入契约和可验证的科学边界。

- 审查了 materials-simulation-skills 的 24 项技能。可按需直接使用上游 `convergence-study` 处理符合幂律误差假设的网格或步长序列，以及 `fair-simulation-packager` 生成文件、单位和引擎来源清单。这两项在本项目中只做了源码或契约检查。通用故障分诊采用较宽的日志关键字，VASP 版本保留了针对具体诊断的原文定位和证据要求。PhyAOS 沿用可执行 JSON 用例的设计，11 项检查器均独立实现。[上游技能清单](https://github.com/HeshamFS/materials-simulation-skills/blob/main/docs/SKILLS.md) · [收敛分析](https://github.com/HeshamFS/materials-simulation-skills/tree/main/skills/core-numerical/convergence-study) · [FAIR 打包](https://github.com/HeshamFS/materials-simulation-skills/tree/main/skills/data-management/fair-simulation-packager) · [上游许可证](https://github.com/HeshamFS/materials-simulation-skills/blob/main/LICENSE)
- 每个目录在 skills/materials 下，包含 Agent Skills 规范的 SKILL.md、独立 Python 脚本 scripts/check.py 和 cases.json。每个脚本以 UTF-8 JSON 文件为输入，输出一份 JSON，status 为 pass、fail 或 unknown。cases.json 用 name、input 和 expected 定义可离线复跑的样例。输入对象由各 Skill 文档定义。
- 实现分为 VASP、晶体缺陷与构型、Wannier/Slurm/科学验证三组，各组编辑独立目录。目录级集成测试将解析元数据，执行全部样例。三组实现齐备后交由未参与实现的子 Agent 验收。
- 物理验收包括 DFT+U 元素顺序、电子与离子判据分离、带电缺陷能量记号、周期晶体对称与空位等价性、MLWF 子空间窗和哈密顿量厄米性。Slurm 辅助读取静态记录，构型枚举仅采用输入定义的几何和对称操作。
- 实现自测包含 81 个合成案例。VASP 检查显式 MD 和声子任务的判据分支，晶体与缺陷组检查四项技能的独立运行，Wannier90 按排除后的 `num_bands` 校验活动能量窗。Wannier 组另覆盖具有虚部的在位对角元，Slurm 组分别检查作业和子步骤记录。技能跨 Agent 自动触发、真实 VASP 或 Wannier90 计算及真实 Slurm 集群尚未验证。
- 首轮独立验收复现四个边界错误。Slurm 会略过可能属于目标作业的截断 ID，Wannier90 检查会对未按能带顺序排列的本征值给出通过，带电与中性缺陷共用的形成能比较及簇展开误差会受十进制输入的浮点舍入影响。已增加 8 个案例并修正。截断 ID 归属不明时返回 `unknown`，明确的失败仍优先。解纠缠检查要求保留本征值非降序，允许简并态。缺陷和簇展开在输出舍入前用精确数值比较，RMSE 上限采用平方比较。DFT+U 文档还补充了固定电荷密度能带的 `LMAXMIX` 检查。[Slurm 字段格式源码](https://github.com/SchedMD/slurm/blob/master/src/common/print_fields.c) · [Wannier90 能窗实现](https://github.com/wannier-developers/wannier90/blob/develop/src/disentangle.F90) · [VASP LDAU](https://vasp.at/wiki/LDAU)
- 独立验收子 Agent 复跑 3 项专项测试及 89 个样例，并另跑 22 个独立临时输入，全部通过。确认完整记录中的失败优先于截断 ID 歧义，等能简并能带仍计数，缺陷形成能和簇展开在容差相等及刚超限时均能正确判断。[技能目录](skills/materials/README.md) · [专项测试](tests/test_materials_skills.py)
- Windows 全量回归执行 55 项，53 项通过。两项本机跳过的真 Docker 用例已有第二阶段 Linux 通过记录。

## 第三阶段 · 13 自动发现物理规律

先用镍氧体系的氧空位对及多空位结构检验自动建模。模型目标为同一参照下的 eV 能量。每条记录声明训练或留出以及超胞族标签。训练阶段按超胞族整组交叉验证，留出能量只用于公式选定后的评分。

- 实现分为周期结构描述符、候选公式与拟合、AutoResearch 标签隔离三个子任务。主流程负责配置、数据划分、预测与可读报告。距离使用 ASE 的周期最小镜像，角度、倾转代理和配位以给定 Ni–O 截断定义。可选晶场分裂、磁矩和跃迁积分由用户提供统一参照的标量。[ASE 周期几何](https://docs.ase-lib.org/_modules/ase/geometry/geometry.html)
- 默认搜索有限复杂度的稀疏模型，以固定单位量归一化后构造 SymPy 表达式。可选 PySR 后端使用同一量纲约定与分组验证。先用已知合成规律检查留出外推，另对用户给定的未标注构型按预测分歧排序。[PySR 接口](https://pysr.ai/v1.5.9/api) · [SymPy 量纲](https://docs.sympy.org/latest/modules/physics/units/dimensions.html)
- 输出可直接交给 02 的独立种子仓库和实验文件。新增可选实验输入协议，训练和留出目标只发送给评价器。合成样例和现有 AutoResearch 回归测试都通过后再进行独立验收。
- 默认稀疏搜索用固定宽度的前向束搜索，逐折重复列筛选、缩放和秩检查。公式以受限算术树储存，SymPy 渲染后与原预测核对。非有限的中间值和复数输入拒绝，避免把公式奇点或复数投影当成有效预测。模型在留出上无法预测时报告失败，训练选择保持可追溯。
- 2026-12-01 跑通 `discover` 的合成样例。三个训练超胞族的交叉验证 RMSE 为约 2.1×10⁻¹⁵ eV，独立族的 RMSE 为约 7.7×10⁻¹⁶ eV，恒定能量基线约 1.13 eV。恢复了以空位对逆平方均值为自变量的 1.1 + 2.6/d² 合成规律，另为两个未标注构型报告预测分歧。这组数据来自生成脚本。[合成生成器](examples/physics_discovery/synthetic.py)
- 端到端用本地模拟 Agent 改善已导出的恒定模型。候选源码和评分器分别由 02 执行，训练及留出目标从候选 stdin 中隔离，留出族标签未进入模型提示。标签交换测试确认留出能量的修改只影响最终评分。独立验收同时确认了训练改善、留出退化后的源码回退。
- 独立验收复现了同一结构可因整数和小数的 JSON 表示不同而跨集合重复，以及周期镜像绕过十进制取整分箱的问题。现先按同一晶胞基底和物种数量索引，再以分数坐标每轴 10⁻¹² 的周期匹配确认一一对应，容许位点顺序变动。跨原点、基底和超胞尺寸的等价关系仍由科研分组表达。
- 独立复验通过离线范围。23 项物理专项测试和 13 项 AutoResearch 测试均通过。额外核对 729 个镜像的三斜晶胞距离枚举、40 种不变性变换、分组和标签隔离、电子特征拟合、奇点与量纲、后续候选排名、跨舍入边界的周期镜像，以及样本外退化时恢复种子源码。
- Windows 最新全量回归执行 80 项，78 项通过，两项本机跳过的真实 Docker 用例已有第二阶段 Linux 通过记录。
- 已用 Python 3.13.0、PySR 1.5.9、Julia 1.11.9 和 SymbolicRegression 1.11.3 完成真实 CLI 拟合。首次依赖安装在 CondaPkg 下载失败，改用 US-West 后完成安装，在独立忽略目录的 Julia 项目启用编译期 `CondaPkg.backend = Null`。第一次实跑的公式含有训练中恒定的配位数，独立复核确认合成数据只支持数值等效。随后在每个拟合分组内剔除恒定列，补了依赖训练折变化的回归用例并重新实跑。
- 最终实际 PySR 运行以退出码 0 完成，选择的公式只使用变化的空位描述符。三折超胞分组交叉验证 RMSE 为 2.0261×10⁻¹⁰ eV，`held-d` 留出组 RMSE 为 2.2726×10⁻¹⁴ eV，恒定基线为 1.13389 eV。两个空位时距离平方与逆平方描述符相互依赖，此合成实验用于检验恢复数值关系和分组外推。原始结果保存在忽略目录 `.phyaos/physics-pysr-venv/project13-pysr-offline.json`，复现脚本同目录。
- 最终独立子 Agent 严格解析 JSON、核对真实依赖版本与输入摘要，复跑全部 10 项模型测试，并从原子坐标独立重算最终公式的留出 RMSE，与原报告相差约 1.01×10⁻¹⁶ eV。项目 13 验收通过。

## 第四阶段 · 09 个人版 AI 科学家

在 13 的 PySR 真机验证期间完成只读调研。首次复现选 Fukui、Hatsugai、Suzuki 2005 的图 1(a–b)，在磁通 1/3 的 Hofstadter 模型中比较两张网格的中间带陈数和离散 Berry 曲率。两份本地临时算式均求得 3×9 与 9×27 的中间带陈数 −2。保持论文的磁布里渊区、边界跳跃相位和逆时针元胞方向，反转边界相位作为符号负对照。图 1(c) 采用另一套连续近似，不属于首个复现范围。[论文公式及图 1](https://arxiv.org/html/cond-mat/0503172v2)

SakanaAI 的实际源码使用带哈希的任务快照和独立最终评价，论文阶段单独校验输入证据与评价结论。拟沿用 PhyAOS 的实验进程、评分协议和只读 Agent 入口。研究报告链接原始数值、逐元胞相位、独立评价与审查回执。Slurm 插件以用户提供的观测记录作为异步证据，科学评价仍检查计算输出。[任务快照](https://github.com/SakanaAI/AI-Scientist-v3/blob/f8ae47d324edcb6c0d430552f1c7729748c0d411/src/pipeline/task_snapshot.py#L551) · [最终评价](https://github.com/SakanaAI/AI-Scientist-v3/blob/f8ae47d324edcb6c0d430552f1c7729748c0d411/src/final_evaluation/runner.py#L1322) · [证据审查](https://github.com/SakanaAI/AI-Scientist-v3/blob/f8ae47d324edcb6c0d430552f1c7729748c0d411/src/orchestrator/paper_evidence_audit.py#L1819)

复现实验计划先冻结问题、来源、预测、对照和数值容差，再运行候选程序。独立评价器用投影算符的四点迹重算每个元胞相位，同时检查周期接缝、最小采样能隙和链接重叠。局部随机规范、反转边界跳跃相位和常数原子模型作为对照。初算在两张网格得到三带陈数 (+1, −2, +1)，中间带最大元胞相位绝对值由 2.24408 降到 0.27279 rad。计划用这些可复核证据区分复现通过、计算执行失败和审查未通过。[论文公式 7–9](https://arxiv.org/html/cond-mat/0503172v2)

实现位于 `phase/04-autonomy`。候选数值程序、投影算符评价器及数学／材料／调度证据适配器按独立文件交给三个子 Agent。主线负责冻结研究任务、限制运行时长、保存逐步骤证据和校验清单，以及可选的只读 Agent 复核。两个数值实现各自从论文公式推导。

- `reproduce fhs-2005` 从冻结问题、来源、假设和对照运行到数值程序、独立评价、校验清单和 Markdown 报告。实际两张网格的三带陈数均为 (+1, −2, +1)，中间带最大相位绝对值由 2.2440769 降到 0.27279083 rad。局部随机规范扰动变化约 4.44×10⁻¹⁶ rad。反转边界得到中间带 +2，常数原子模型三带均为零。数学证据通过 Hermiticity 和 trace 检查。演示附有 13 合成材料模型及由 pending、running 到完成的本地 Slurm 观测副本。
- 2026-12-01 实跑归档为 `.phyaos/science-09-demo/reproductions/7d3f04e545ac4e4a8f5959f0c894f374/`，15 个文件，证据 SHA-256 为 `ece7390d06125a41d69cd5fed64c60612756d4ceb5bdabe77f9d78007f3cb091`。独立子 Agent 用 SciPy 重新构造波函数并遍历所有元胞和周期接缝，最大差异约 6.7×10⁻¹⁶ rad。最新专项共 30 项，全部通过。Windows 全量回归执行 110 项，108 项通过，两项本机跳过的 Docker 用例已有托管 Linux 实跑记录。
- 首轮独立验收复现了可重建清单后绕过缺失日志或矛盾结论的问题。已要求两组进程输出、冻结协议和相应报告证据，并由安装版本的独立评价器重新计算。复测拒绝缺失日志、认证了错误评价的进程输出、保留总陈数的伪造逐元胞值。要求 Agent 复核的归档还必须有相同后端成功批准并匹配本次证据摘要，复测拒绝删除回执、后端错配、超时后改为批准和陈旧回执。
- 原生 Claude 的额外只读复核运行 `8478da5f37f84caca42b3a766878a469` 数值阶段已完成，审核等待 100 秒后超时，归档保持 pending。模拟审批路径及真实独立子 Agent 均完成复核。wheel 已独立安装验证打包的 Slurm 检查器。09 通过原提案的首个论文核心结果复现标准。现有入口覆盖预定义论文及本地材料和调度证据，开放文献发现和针对未知论文的自主假设设计待扩展。

## 第四阶段 · 10 科学假设竞争

沿用 Google Co-Scientist 中提出、比较、去重和组合假设的流程。实际预测排名使用带来源的观测和预先声明的误差模型。可选的生成 Agent 只接收问题与实验设计，独立数值评分使用其返回的预测及本地观测。[Co-Scientist 论文](https://doi.org/10.1038/s41586-026-10644-y)

三个子 Agent 的实现范围为观测证据评分、预期实验区分度、假设近重复和显式组合。主线负责输入契约、实验单位和证据来源检查、独立阶段调用与氧空位合成示例。各派生假设先冻结父代权重，再用相同观测比较。数值分歧、反证条件和测量误差保留在报告。实现提交为 `5d73513`。

- 观测与预测的标准差合并，绝对标准化残差不超过 1 时为支持，达到 3 时给出反证。只有预先声明的反证实验发生矛盾才判为证伪。剩余候选在共享观测上用量纲无关的相对高斯对数似然排名。此范围涵盖观测到的候选差异。
- 首轮独立验收发现，被证伪的窄范围假设会意外抹掉剩余候选的公共观测。改为个体证据判定后再计算剩余候选共有的观测。另修复方向相反的近似表述被合并、重复或嵌套组合会先调用生成模型、极端小权重遗漏平均值贡献等情况。
- 组合保留各高斯分支并用加权密度评分。逐条观测的密度可来自不同分支，分数相加时假设观测在预测模型下独立。支持或反对标签要求各分支一致。双峰间隙反例的独立评分为 −2500.34657，修正后产生反证。可用均值与方差做实验区分和成本排序，同均值分布形状差异与跨观测共同潜变量需要另行检验。
- 2026-12-01 独立复验 29 项全通过。合成氧空位数据的排名为 screened、screened_tilt_mix、tilt，弹性能候选证伪，冻结氧骨架以 2.80365204 的区分度成本分排首位。合成结果在 `.phyaos/science-10-demo/final.json`。真实 Runtime 与本地模拟后端的回放确认模型工作树只获得问题、实验设计和保留 ID，生成接口未使用真实外部后端。[合成输入](examples/hypothesis_arena/oxygen_vacancy.json)

## 第四阶段 · 20 科研工具工厂

工具契约采用 JSON Schema 2020-12，验收输入和留出预期由操作者提供。候选可由已支持的后端在项目隔离工作树编写，也可显式登记人工脚本。候选程序与已发布程序统一复用 02 的受限 Docker 执行器。容器镜像、源码、契约与测试集摘要绑定同一条验收报告。发布要求最新报告通过以及明确的人工审核和 JSON 标准输入输出权限。[JSON Schema](https://json-schema.org/draft/2020-12) · [引用规则](https://python-jsonschema.readthedocs.io/en/stable/referencing/) · [Docker 创建](https://docs.docker.com/reference/cli/docker/container/create/)

子任务分别负责标准契约和验收用例、SQLite 版本登记与权限审核、周期配位样例及真实容器测试。主线将登记、生成、隔离测试、审批发布、发现和调用串联到正常 CLI。旧评价与身份重复测试在本地回归，容器验收复用 GitHub 托管 Linux 环境。

- 草案、评价和发布版本保存在 SQLite。发布事务只使用绑定同一来源和完整契约的最新合格评价，显式记录审核人及 `json-stdio` 权限。已发布脚本和固定镜像 ID 随版本保留。相同源码与输入输出结构的跨名称复制会被拦截，工具发现只列已发布版本。
- 集成测试发现局部 JSON Schema 资源可与标准元模式 URI 重名，预检和运行时会取到不同定义。现在在传给验证器前显式展开本地资源注册表，保持禁止外部检索。CLI 使用统一的 `draft` 状态。周期配位示例先归约单个坐标再相减，保留大周期平移下的小坐标差。合成案例覆盖常规邻居、周期接缝和大平移精度。
- 2026-12-01 独立子 Agent 复跑本地专项，23 项通过，2 项真实 Docker 用例在 Windows 跳过。另在真实 Git worktree、真实 Runtime 与本地模拟提供商进程上核对生成路径。候选只收到冻结接口和空脚本，未接收留出标签，生成结果保持草案。本轮生成流程未调用真实模型服务。
- 托管 Ubuntu 24.04 和 Docker 28.0.4 对 `b20241ef2da90020a11582a70bbeb358e19cc6e7` 完成真实验收。工具工厂 25 项、共用隔离执行器 8 项全部通过，零跳过。确认真实周期配位脚本能在审批后使用同一固定镜像调用，错误留出标签阻止发布和调用，候选和评分容器隔离，超时容器会清理。独立验收子 Agent 已核对作业日志。[Linux Docker 作业](https://github.com/LHCstat/PhyAOS/actions/runs/46632563547/job/142590608014)
- 最终 Windows 全量回归执行 164 项，160 项通过。4 项本机 Docker 跳过均在同一托管 Linux 作业中通过。
