# Phase 6 学习辅助 PCG

## 6.1 归档数据导出

在 `03_PCG工程` 执行 Python 3.11 或更新版本。

```powershell
py -3 -X utf8 -B -m learning_pcg
py -3 -X utf8 -B -m unittest learning_pcg.test_dataset
```

输入是 `../04_PCG实验输出/runs`、`configs/phase6_dataset_v1.json` 和其中指定的逐代检查点。默认写入 `../04_PCG实验输出/learning/phase6_b0_protocol_v1`。可使用 `--output` 指定独立复算目录。已存在的数据集只有逐字节一致才通过检查。更新导出规则或数据清单后使用新的版本目录。

默认核验全部布局、评分、摘要和 manifest 文件的 SHA-256。逐局检查文件存在及证据清单链接，同一档案内每个唯一 Layout 按哈希固定抽查一份原始战斗文件的 SHA-256。需要逐个重读原始战斗文件时使用 `--verify-all-episodes`，并以 `--output` 指定另一目录。验证级别会进入输出清单。

| 文件 | 每行记录 | 用途 |
| --- | --- | --- |
| `dataset_requests.csv` | 一个归档评价请求 | 检查失败、重复、缓存复用和证据来源 |
| `dataset_layouts.csv` | 一个证据核验过的 Layout 哈希 | 使用清单列出的 `f_` 特征预测各标签 |
| `dataset_edits.csv` | 一个带亲代的候选请求 | 区分单步、宏操作、多步序列及失败，有条件地读取父子分差 |
| `dataset_transitions.jsonl` | 一个起止 Genome 哈希与实际动作相符的记录 | 重建已观察的起止状态。未知的动作掩码与终止信号为空 |
| `dataset_manifest.json` | 一个数据集 | 记录源、协议、证据和输出 SHA-256、模型输入清单、划分与覆盖 |
| `DATASET_REPORT.md` | 一个数据质量报告 | 查看独立谱系、训练标签与动作覆盖 |

地图特征均从求值前的 Layout 计算。距离和面积用原 Layout 的模型单位，所有收录档案采用同一评价倍率。地图哈希、根种子、run、派生顺序、求值结果与状态字段用于审计或标签，训练应明确使用 `layout_features` 白名单。编辑表保留已执行的动作和求值后信息，分别服务于操作标签与审计。

划分按根种子固定。先用无标签哈希排序将 B0 的八个初始谱系分配到 5 个训练、1 个验证、2 个测试，其余独立根种子按哈希分桶。共享 G0 和重复 Layout 继承同一划分。跨集合档案参考的结果及其后代保留在 `excluded`，用于核验来源和失败原因。已有正式独立布局和扰动排除。全部数据来自归档草案协议。

## 6.2 地图评分代理与固定配额离线对照

从 `03_PCG工程` 使用已有 PCG Python 环境，确保可导入 NumPy、SciPy 和 pymoo。以下命令将可选学习依赖装在课程仓库的 `.tools/phase6-ml`，原环境的依赖版本仍可用于现有实验。

```powershell
# 将以下路径设为本机已能运行 PCG 的 Python。
$pcgPython = 'D:/GODOT Prams/boss-level-pcg/evolution/.venv/Scripts/python.exe'
$phase6Deps = Join-Path (Split-Path (Get-Location).Path -Parent) '.tools/phase6-ml'
& $pcgPython -X utf8 -m pip install --no-deps --target $phase6Deps -r learning_pcg/requirements-phase6.txt
$env:PYTHONPATH = $phase6Deps
& $pcgPython -X utf8 -B -m unittest -v learning_pcg.test_dataset learning_pcg.test_surrogate
$recheck = Join-Path $env:TEMP ('ratking-phase62-' + [guid]::NewGuid().ToString('N'))
& $pcgPython -X utf8 -B -m learning_pcg.surrogate --config configs/phase6_surrogate_v1.json --output $recheck
```

CLI 默认读取 `phase6_b0_protocol_v1`，并写入 `../04_PCG实验输出/learning/phase6_surrogate_offline_v1`。已有输出时请用 `--output` 指定新目录。运行记录含 `metrics.json`、`predictions.csv`、`REPORT.md`、`models.joblib` 和 `runtime.json`，其中复跑耗时随机器和负载变化。

仅在训练谱系选择模型，验证谱系确定预测区间，测试谱系评估泛化。固定送评配额的对照使用已归档的实际评分，并保存各策略会送评的布局 ID。详情见 [6.2 验收报告](../reports/combat_v3/PHASE6_SURROGATE_ACCEPTANCE.md)。

## 6.3 同亲代单步编辑收益

复用 6.2 的 PCG Python 和学习依赖。从 `03_PCG工程` 执行以下命令，Godot 与 DepthmapX 的本机路径见配置文件。

```powershell
& $pcgPython -X utf8 -B -m learning_pcg.edit_gain collect --config configs/phase6_edits_v1.json --workers 8
& $pcgPython -X utf8 -B -m learning_pcg.edit_gain analyze --config configs/phase6_edits_v1.json
& $pcgPython -X utf8 -B -m unittest -v learning_pcg.test_edit_gain
```

默认档案为 `../04_PCG实验输出/learning/phase6_paired_edits_measured_v1`。`collect` 固定亲代和编辑提案，分别保存有效评价证书、无效提案及原因。同一配置重复执行会核验已完成证书并继续缺失的工作。独立重跑可同时给 `collect` 和 `analyze` 传相同的 `--output`。`collect --limit-parents 1` 可先检查一组亲代，正式分析前需补齐所有已登记组。

`analyze` 使用训练亲代拟合评分差与证据完整概率，验证亲代定标区间，测试亲代检验推荐结果。输出包括 `metrics.json`、`predictions.csv` 与 `models.joblib`。每个可排名的留出亲代中，随机、历史动作均值与学习排序都只占一个比较名额。比较直接使用已认证的四轴实测分与实际拓扑。B0 与正式实验的运行路径独立。 [6.3 验收报告](../reports/combat_v3/PHASE6_EDIT_GAIN_ACCEPTANCE.md)

## 6.4 上下文 Bandit

使用现有 PCG Python，无需引入新的学习库。按轮冻结共同起始前沿，三种策略以同一亲代和同一合法提案池决策。`run` 自动完成或续接，`verify` 重建已归档决策、校验已有结果和证书。先运行一轮可加 `--through 0`，再次执行完整命令续接。 [6.4 验收报告](../reports/combat_v3/PHASE6_BANDIT_ACCEPTANCE.md)

```powershell
& $pcgPython -X utf8 -B -m learning_pcg.bandit run --workers 8
& $pcgPython -X utf8 -B -m learning_pcg.bandit verify --workers 2
```

## 6.5 两步 PCGRL 与 6.6 接入检查

在 8 个训练亲代上使用 Gymnasium 和表格 Q-learning。训练回报取几何代理，未参与训练的测试亲代用统一 Godot、DepthmapX 测量终点四轴。初始布局、每步掩码、编辑和终止状态保存在学习档案。`verify` 重跑训练与动作选择并复查相同终点，不新开测量。

```powershell
$phase6Rl = Join-Path (Split-Path (Get-Location).Path -Parent) '.tools/phase6-rl'
& $pcgPython -X utf8 -m pip install --no-deps --target $phase6Rl -r learning_pcg/requirements-pcgrl.txt
$env:PYTHONPATH = "$phase6Deps;$phase6Rl"
& $pcgPython -X utf8 -B -m learning_pcg.pcgrl run --workers 8
& $pcgPython -X utf8 -B -m learning_pcg.pcgrl verify --workers 2
& $pcgPython -X utf8 -B -m learning_pcg.review
```

接入检查只读取实际归档，按各组件门槛登记 B/D/E/F/G。未通过的组件保留试验档案。合格组件的 G0–G2 遗传对照须另建实验档案。本入口不修改 B0、原始输入或正式评价预算。

## 6.7 查看学习实验

双击工程中的 `Open Viewer.cmd`，在侧栏「工作区」切换到「学习实验」。可查看实测／预测对照、四轮算子决策和概率、两步编辑的几何训练曲线、逐步地图与终点真实评分，以及 6.6 接入判定。

## 6.8 V1 诊断与真实两步编辑树

从 `03_PCG工程` 使用已有 PCG Python。`diagnosis` 只读历史证书并重放几何。`smoke` 锁定八个亲代与全树，实测前两个亲代。`run` 只在冒烟通过后继续，复用冒烟证书。`verify` 复算已有树并校验证书，缺少真实文件时直接停止。

```powershell
$pcgPython = 'D:/GODOT Prams/boss-level-pcg/evolution/.venv/Scripts/python.exe'
$toolRoot = Join-Path (Split-Path (Get-Location).Path -Parent) '.tools'
$env:PYTHONPATH = (Join-Path $toolRoot 'phase6-ml') + ';' + (Join-Path $toolRoot 'phase6-rl')
$env:OPENBLAS_NUM_THREADS = '1'
& $pcgPython -X utf8 -B -m learning_pcg.pcgrl.v2.diagnosis
& $pcgPython -X utf8 -B -m unittest learning_pcg.test_phase68_diagnosis learning_pcg.test_phase68_tree
& $pcgPython -X utf8 -B -m learning_pcg.pcgrl.v2.edit_tree smoke --workers 8
& $pcgPython -X utf8 -B -m learning_pcg.pcgrl.v2.edit_tree run --workers 8
& $pcgPython -X utf8 -B -m learning_pcg.pcgrl.v2.edit_tree verify --workers 2
```

正式请求保持为 0。新增实测总额最多 56 个逻辑节点和 672 局逻辑战斗，冒烟计入总预算。已评价 Layout 的重复出现保留原路径并复用同条件证书。在 Viewer 的「学习实验」选择 **6.8.1 V1 诊断** 或 **6.8.2 真实两步树**。 [V1 诊断报告](../reports/combat_v3/PHASE68_V1_DIAGNOSIS.md) · [两步编辑树报告](../reports/combat_v3/PHASE68_MULTI_STEP_VALUE.md)

## 6.8.2b 战斗可评性审计

沿用上节的本地 Python 环境。审计只读 6.8.2 证书与原对局，向单独的学习目录写入轻量分析表。重新执行会核对输出与已发布表一致。Viewer 的「学习实验 → 6.8.2b 战斗可评性审计」可读取这些表，父子地图使用本地原 Layout 包。 [审计报告](../reports/combat_v3/PHASE68_COMBAT_FEASIBILITY_AUDIT.md)

```powershell
& $pcgPython -X utf8 -B -m learning_pcg.pcgrl.v2.combat_audit
```

## 6.8.2c 固定输入辨因

沿用本节 Python 环境。对已完成归档执行 `verify` 可重新核对真实回放和轻量对照，重复核验无需再开局。使用 `prepare` 可核对冻结方案。原批准预算已使用 8/8，不另建输出目录启动新的试验。 [固定输入报告](../reports/combat_v3/PHASE68_FIXED_INPUT_DIAGNOSIS.md)

```powershell
& $pcgPython -X utf8 -B -m learning_pcg.pcgrl.v2.fixed_input verify
```
