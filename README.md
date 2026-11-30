# PhyAOS

PhyAOS 是面向计算物理工作流的 Agent 框架。模块 01 提供统一的 Markdown 任务入口、Git worktree 隔离、超时和可重试的本地执行结果。

## 快速开始

需要 Python 3.11+、Git，以及 PATH 上已完成登录的后端 CLI。Codex 和 Claude Code 使用各自的本地认证，Antigravity 对应命令为 agy。CLI 仅调用操作者选择的后端。

从本仓库根目录执行以下命令。--repo 指向有至少一个提交的 Git checkout。

~~~sh
python -m phyaos run examples/smoke.md --backend codex --repo .
python -m phyaos run examples/smoke.md --backend claude --repo .
python -m phyaos run examples/smoke.md --backend antigravity --repo .
~~~

运行前可用 python -m pip install . 安装命令 phyaos。

## 运行和恢复

- 默认权限为 read-only。可用 --permission workspace-write 允许后端修改本次 worktree。Codex 使用 CLI 工作区沙箱，Claude Code 使用 --restricted 并限制可用工具，Antigravity 采用 plan 或 accept-edits 模式及厂商支持的终端沙箱。后端行为仍取决于各自配置和宿主环境。只对可信仓库和任务使用本工具。
- --timeout 以秒为单位限制后端墙钟时间，默认 120。Git 命令有独立超时，进程清理可能额外耗时。费用、额度和网络权限由后端及宿主管理。
- 每次运行以已提交的 Git 版本为起点。任务文档可来自任意位置，Agent 能看到的仓库内容以该提交为准。运行结果、后端标准输出和诊断，以及 worktree 均保存在 .phyaos/runs/<run_id>/。可在子命令前通过 --state-dir 指定其他本地位置。
- run 返回一个 JSON 对象。状态 succeeded 表示后端完成并返回可解析的回复，任务本身的正确性由调用者核对。退出码 0、2、3、4、124、130 分别表示成功、输入或前置条件错误、后端缺失、执行失败、超时和中断。
- 用 python -m phyaos show <run_id> 查看历史结果。用 python -m phyaos retry <run_id> 从同一提交重新执行已保存的任务。若进程意外退出并留下 running 记录，确认停止后加 --allow-incomplete。
- 执行目录不会自动删除。需要回收时先检查并保存改动，再对对应路径执行 git worktree remove <worktree>。运行目录可能包含科研任务和模型输出，应留在本地。

后端版本与兼容性、架构选择、已知限制和后续开发进度见 [PROJECT_STATE.md](PROJECT_STATE.md)。持久化记录契约见 [run-v1.schema.json](schemas/run-v1.schema.json)。

## AutoResearch

optimize 先评估已有版本，再让指定 Agent 在独立 worktree 中修改候选。独立评价程序使用预测结果和运行时间打分。训练分数严格改善且达到设定阈值时，候选才成为下一轮起点。可选留出集在搜索后评估原始版与入选版，若入选版退步或无法成功评分，则交付已通过留出评估的原始版。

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

## 计算材料学技能库

每个 Skill 都提供可加载的 SKILL.md、独立运行的检查脚本和可复跑用例。[技能目录和用法](skills/materials/README.md)

## 验证

~~~sh
python -m unittest discover -s tests -v
~~~

测试使用临时 Git 仓库和本地子进程，无需 API 密钥。

真实容器测试可在 Linux Docker 引擎可用时运行。在当前终端将 PHYAOS_DOCKER_TEST_IMAGE 设为已存在的 Linux Python 镜像引用，再执行上面的测试命令。
