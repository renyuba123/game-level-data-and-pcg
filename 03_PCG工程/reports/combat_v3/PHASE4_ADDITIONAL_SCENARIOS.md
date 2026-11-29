# Phase 4 额外场景复核

本轮完成遗传改进计划 §3.3 的额外场景复核。按此前三组同亲代对照和 G4 实际采用的唯一拓扑替换，登记四组三联布局。每组都包含原亲代、同亲代普通编辑和同亲代拓扑编辑。12 张布局各运行 3 种 `paced` 策略 × 4 个新扰动 `2600–2603`，总计 144 局。所有源 Layout、空间分析与原始记录由档案证书核验。仍使用 `near_1_-1`、地图倍率 1.5 和原 S/F/P/D 评分。S 直接读取已核验的原空间数据，实际新增 Depthmap 分析为 0。

这些布局均已参与开发。本次新增的是扰动条件，正式独立布局与正式验收数据继续隔离。原 12 局成绩与原进化结果保留原值，额外场景没有反馈给历史搜索。优化请求与正式请求均为 0。 [预登记](../../../04_PCG实验输出/diagnostics/phase4_extra_scenarios_v1/registration.json)

## 胜负与计分

| 组 | 原场景普通→拓扑胜局 | 新场景亲代胜／死／超时 | 新场景普通胜／死／超时 | 新场景拓扑胜／死／超时 |
| --- | --- | --- | --- | --- |
| 913 | 11→12 | 11／0／1 | 12／0／0 | 12／0／0 |
| 1643 | 4→6 | 3／8／1 | 6／5／1 | 5／7／0 |
| 2339 | 3→8 | 1／11／0 | 2／2／8 | 5／7／0 |
| 177 G4 | 12→9 | 6／6／0 | 11／1／0 | 8／4／0 |

四张普通布局合计 31/48 胜，四张拓扑布局合计 30/48 胜。原场景对应 30/48 与 35/48。按匹配场景，新的 48 对中拓扑编辑独胜 6 局，普通编辑独胜 7 局，其余 35 局胜负同类。汇总描述了这四组布局在指定扰动下的变化。

2339 的亲代在新场景仅有一条胜利轨迹，D 的证据不足，结果文件保留为空。

| 组 | 新场景 F 普通→拓扑 | 新场景 P 普通→拓扑 | 新场景 D 普通→拓扑 |
| --- | ---: | ---: | ---: |
| 913 | 54.48→66.98 | 86.13→76.96 | 14.27→11.11 |
| 1643 | 59.18→55.63 | 59.53→71.23 | 20.58→23.93 |
| 2339 | 20.97→52.84 | 31.45→67.10 | 15.25→19.11 |
| 177 G4 | 53.45→66.28 | 81.00→80.74 | 21.81→24.77 |

Seed 2339 的拓扑编辑在两批条件中都提高 F/P/D 和胜局。新场景由 8 局超时变为无超时，其中 2 个原超时场景转为胜利，6 个转为死亡。Seed 1643 的胜局和 F 优势没有复现，P/D 仍提升。Seed 913 在两张编辑布局上全部获胜，压力和路线多样性仍存在取舍。177 G4 的拓扑编辑提升 F 和 D，减少了胜局。四对结果支持保留可回放个案，当前证据未达到原计划的整代稳定收益门槛。 [各策略和逐局证据](../../../04_PCG实验输出/diagnostics/phase4_extra_scenarios_v1/summary.json)

在预登记顺序首个由超时转胜利的场景 `occlusion_2601` 中，Seed 2339 的拓扑编辑移动左翼 `left_inner`／`left_low` 隔墙。两张图均在 0.50 秒首次命中。拓扑编辑将首次补给拾取从 4.00 秒提前至 2.47 秒，16.28 秒进入第二阶段并于 33.93 秒击杀。普通编辑在 180 秒结束时还没进入第二阶段。两个固定输入重放的帧、事件与终局逐项一致。这组日志记录了新的补给、再交战和击杀顺序，单次配对无法拆分每一几何细节的作用。 [匹配复播](../../../04_PCG实验输出/diagnostics/phase4_extra_scenarios_v1/paired_replay/summary.json)

[同尺度布局和实测轨迹](../../../04_PCG实验输出/diagnostics/phase4_extra_scenarios_v1/paired_replay/layouts.html)

## 工程验收

真实首轮执行了 12 个 Godot 批次和 144 局，约 171 秒墙钟。所有回合通过资源与通道审计。首轮使用六工作进程，换两工作进程复核得到同一配对结果哈希，新增局数为零。历史 G4/G8 对照 Viewer 新增每代实际增益、当前请求最高 Q、幸存者均值和中位数，以及完整评分样本数。可用归档补算旧报告缺少的展示统计，源档案保持原样。 [恢复检查](../../../04_PCG实验输出/diagnostics/phase4_extra_scenarios_v1/resume_verification.json) · [离线真值对照](../../../04_PCG实验输出/diagnostics/phase4_extra_scenarios_v1/g4_comparison_metrics.html)

复核未使用预留独立布局，70% 正式准入仍待独立验证。区域收益 G8 和拓扑探索 G4 的原门槛判定维持，正式 G20 和 Phase 5 未启动。

从工程目录使用现有 Python 环境可重新核对本轮已登记的结果。源与实现校验通过时直接复用已认证回合。

```powershell
$pcgPython = 'D:/GODOT Prams/boss-level-pcg/evolution/.venv/Scripts/python.exe'
$pcgOutput = '../04_PCG实验输出'
& $pcgPython -X utf8 -B tools/review_phase4_additional_scenarios.py `
  --archive "$pcgOutput/runs" `
  --pair-trial "$pcgOutput/diagnostics/phase4_regional_credit_v1/replication/topology_edit_paired_trial" `
  --output "$pcgOutput/diagnostics/phase4_extra_scenarios_v1" `
  --godot 'D:/steam/steamapps/common/Godot Engine/godot.windows.opt.tools.64.exe' --workers 2
```
