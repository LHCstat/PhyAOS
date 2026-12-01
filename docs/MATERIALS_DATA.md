# 材料计算数据导入

`materials-import` 从本地文件读取 VASP 结构、输入和运行证据，并核对可选的 Wannier90 输出及能量表。默认把审计报告写到标准输出。`--dataset` 输出可直接交给 `discover` 的 JSON。把科研数据和由其生成的结构、能量与证据报告保存在有权访问的本地目录中。

```sh
python -m pip install -e ".[research]"
python -m phyaos materials-import manifest.json --root /path/to/local-data > audit.json
python -m phyaos materials-import manifest.json --root /path/to/local-data --dataset > dataset.json
python -m phyaos discover dataset.json
```

审计退出码 `0` 表示可生成数据集，`4` 表示数据集被阻塞。即使被阻塞，默认模式也会输出逐样本证据和问题。清单或路径参数无效时返回 `2`。`--dataset` 在数据集被阻塞时以 `4` 退出并输出错误消息。

## 清单

清单是 UTF-8 JSON。`source.id` 和 `source.revision` 定位数据来源及快照。`source.classification` 由清单作者声明，取值为 `synthetic`、`real` 或 `unverified`。`license` 和 `access` 可按团队内部流程声明。程序保留这些声明和源文件 SHA-256 供审计。

以下片段展示一条合成记录。生成数据集需要至少两个训练超胞族和一个独立留出族。

```json
{
  "schema_version": 1,
  "source": {
    "id": "synthetic-vacancy-example",
    "revision": "v1",
    "classification": "synthetic"
  },
  "study": {
    "target_reference": "VASP zero-smearing total energy per matched cell",
    "energy_kind": "sigma_zero",
    "geometry_stage": "initial"
  },
  "samples": [
    {
      "id": "candidate-01",
      "group": "supercell-family-a",
      "split": "train",
      "protocol": {
        "vasp_version": "6.x fixture",
        "functional": "PBE",
        "potentials": {"Ni": "fixture-Ni", "O": "fixture-O"}
      },
      "structure": {
        "parent_id": "parent-setting-a",
        "supercell_matrix": [[2, 0, 0], [0, 2, 0], [0, 0, 1]],
        "strain": [[0, 0, 0], [0, 0, 0], [0, 0, 0]],
        "equivalence_id": "canonical-parent-orbit-01",
        "vacancies_fractional": [[0.25, 0.25, 0.125], [0.50, 0.125, 0.125]]
      },
      "artifacts": {
        "poscar": {"path": "run01/POSCAR"},
        "incar": {"path": "run01/INCAR"},
        "kpoints": {"path": "run01/KPOINTS"},
        "oszicar": {"path": "run01/OSZICAR"},
        "outcar": {"path": "run01/OUTCAR"},
        "wannier_hr": {"path": "run01/wannier90_hr.dat"}
      }
    }
  ]
}
```

- 源文件路径使用根目录下的正斜杠相对路径。每项可声明预期 `sha256`。导入器先对同一份字节计算校验值，再解析文本。可读状态、字节数、校验值和格式问题记录在报告中。已声明但缺失的 VASP 或能量表文件会排除样本。静态运行可只声明 OSZICAR，并由其中唯一完整的离子步和 SCF 末步支持完成判定。
- `geometry_stage` 为 `initial` 时使用 POSCAR 和 `vacancies_fractional`。取 `relaxed` 时使用 CONTCAR 和 `relaxed_vacancies_fractional`。预测未弛豫构型时，应提供最初候选结构的 POSCAR，避免把后续静态计算用到的弛豫几何导入为预测特征。`study.descriptor_settings` 可传入现有发现模块的截断半径。
- `group` 为独立超胞族，`equivalence_id` 是从完整母相位点占据关系得到的对称等价标识。清单作者应在拆分前核实原点、基底转换和周期重复超胞中的等价关系。导入器拒绝已知等价标识或相同晶胞表示跨训练与留出，也拒绝重复样本 ID。
- `energy_kind` 支持 `free`（`TOTEN`）、`sigma_zero`（`E0` 或 `energy(sigma->0)`）和 `without_entropy`。输出保留各来源能量。同一口径的跨源差值超过 `2e-5 eV` 时，记录冲突并排除样本。可声明 `energy_table` 文件以及样本级 `energy_table_row`，后者包含 `id_column`、`id`、`energy_column`、对应 `energy_kind` 和 `unit: "eV/cell"`。CSV 必须唯一匹配行，且结构、计算设置和收敛证据仍需独立提供。 [VASP OUTCAR](https://vasp.at/wiki/OUTCAR) · [VASP OSZICAR](https://vasp.at/wiki/OSZICAR)
- 导入器只为同一母相、原子组成、空位数、应变、声明计算协议及可比 INCAR/KPOINTS 的样本生成总能量数据集。`protocol` 包含 VASP 版本、泛函、每种元素的 PAW 势标识及其他需要保持一致的设置。由 `supercell_matrix` 和初始 POSCAR 晶格解出母相晶格，比较共同母相基底中的度量张量，允许全局旋转及同规模超胞的不同整数变换。比较采用 `1e-5 Å²` 的绝对容差与 `1e-7` 的相对容差。报告保留实际反推值和精确证据哈希，队列资格单独应用数值容差。跨化学计量或跨规模研究需要另行定义形成能或相对能量、匹配参照和单位归一化。 [ASE 超胞约定](https://docs.ase-lib.org/ase/build/supercells.html)
- 导入器从 OSZICAR 的完整 SCF 轮次校验 `EDIFF`。已声明 OUTCAR 时，单个运行终止标记及其后续计时记录须有效，OUTCAR 与 OSZICAR 须有共同的能量口径。多个运行串接或终止标记后的未知输出会排除样本。对弛豫，OUTCAR 的运行结束和达到精度标记须与数值证据吻合。负 `EDIFFG` 读取最终完整力表并检查所有原子力范数，正 `EDIFFG` 使用最后两个离子步的自由能差。当前力范数判断适用于无约束弛豫，对约束自由度采用保守判断。显式 MD、固定步数以及缺少足够终止证据的运行不能进入数据集。OUTCAR 可用时，程序核对其中识别出的实际 INCAR 设置。 [VASP EDIFF](https://vasp.at/wiki/EDIFF) · [VASP EDIFFG](https://vasp.at/wiki/EDIFFG)
- Wannier90 `wannier_hr` 复用软件库中的格式、简并和数学厄米性检查器。`wannier_wsvec`、`wannier_win`、`wannier_wout` 可作为有哈希的辅助文件记录。电子描述符的跨构型比较还需证明 Wannier 轨道、规范、自旋通道、适用的 Wigner–Seitz 矫正与能带插值误差一致。当前离线数据集使用结构描述符，报告保留可读的局域与总磁矩证据。 [Wannier90 输出文件](https://wannier90.readthedocs.io/en/latest/user_guide/wannier90/files/)

## 独立验收

合成样例通过测试构造，覆盖显式文件清单、哈希冲突、能量口径、弛豫终止、可比性和留出隔离。真实 La₃Ni₂O₇ 氧空位数据的样本资格和模型泛化待使用获准的本地工作副本验收。仓库文件名及 Git 提交元数据可以辅助准备清单，实际能量口径、母相位点、有效计算设置和所需独立超胞族仍须用原始证据核对。

```sh
python -m unittest discover -s tests -p 'test_materials_import.py' -v
```
## 模型比较

发现报告保留清单声明的数据分类、数据集哈希及几何阶段。先冻结超胞族与训练、留出划分，再运行模型。距离基线使用空位间最小镜像距离的逆平方均值。局部结构基线使用桥氧键角、Ni 配位和 Ni–O 键长畸变。初始和弛豫结构用于不同的预测问题，候选只能使用所声明的分析阶段。

可在 `discover` 输入中提供 `cluster_expansion` 对象，其中 `source` 记录生成方法与固定母相，`columns` 列出最多 16 个无量纲相关量。各 `samples` 行用 `cluster_correlations` 按同一顺序供值。例如用 icet 预先冻结母相、占位、超胞映射、二体和三体簇空间，并保存软件版本及生成输入的哈希。模型仅用训练能量拟合，簇相关需要在能量盲态下定义。训练折误差范围是描述性结果，超胞族少时无法据此校准预测区间。 [icet 的簇展开工作流](https://icet.materialsmodeling.org/get_started/workflow.html)
