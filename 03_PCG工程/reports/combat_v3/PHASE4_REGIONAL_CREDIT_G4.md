# Phase 4 区域收益初筛与重复性试验

区域收益版通过 G4 工程初筛。它扩大了四维 Pareto 档案覆盖，最高 Q 与单项 P 未超过原 B。最大贡献来自保留的探索名额，单种子结果无法判断区域优先权分配是否带来稳定提升。

## 协议与结果

三组共享 8 张 G0 的 Layout、DepthmapX 分析及同一组 12 局 Godot 证据。固定 `near_1_-1`、地图倍率 1.5、`paced`、400 图纸单位分析网格及 S/F/P/D 评分协议。每组 G0–G4 计 40 次请求，累计 HV 使用归一化 S/F/P/D 和零参考点。Q 仅用于展示。

区域收益版每代从原 B 的六个重点位中取两个，把区域重排优先权分给过去平均贡献较高的翼区。单个子代新增 HV 相对整组评价前的上一代累计档案计算，零增量和回退纳入分母。历史 B 提供聚合先验；本次运行只使用已提交代次的实测反馈，不改变其他编辑位和 Pareto 生存逻辑。

| 组 | G0 HV | G1 | G2 | G3 | G4 | 完整评分 | 历史最高 Q |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 原 B | 0.146057 | 0.150331 | 0.158765 | 0.165070 | 0.169831 | 38/40 | 65.98 |
| 区域收益 B1 | 0.146057 | 0.150215 | 0.159630 | 0.183054 | 0.184025 | 40/40 | 65.79 |
| 随机 C | 0.146057 | 0.147630 | 0.157637 | 0.169445 | 0.169610 | 29/40 | 67.02 |

B1 的 G4 相对 B0 增加 0.014194，较 G0 增加 0.037968，完整评分多两次。三个 G4 门槛均通过。G4 历史 D 最高 36.35，原 B 为 32.34。B1 与 B0 各有 13 个无标签拓扑类，C 有 15 个。13 个合法子代实际改变了房间邻接图。首次运行使用 6 个工作进程，约 13.4 分钟，真实运行 384 局战斗和 640 次 DepthmapX 调用，另外继承 96 局已验证 G0 战斗证据。

八个区域收益位均实现了记录中的重排，最大的单独前沿增量约 0.00060。G3 最大贡献 `single-3-07` 来自常规探索位，对 `single-1-05` 的东翼进行重排。子代保持基本邻接拓扑，D 达 36.35，8/12 胜，单独加入 G2 档案的 HV 增量为 0.02219。相对档案前沿的单独增量会重叠，不能相加当作代际增量。初筛结论适用于整套抽样与编辑策略，保留探索名额有直接证据。

敏感性复算中，从 B1 已评价的集合移除 `single-3-07`，G4 HV 降至 0.163707；只排除八个区域收益位的结果，G4 HV 为 0.183184。此复算保留其他已经产生的后代，无法作为移除算子后重新演化的反事实。它能确认本次分差集中在一个探索产物，必须用新种子检验其重复性。[敏感性原始结果](../../../04_PCG实验输出/diagnostics/phase4_regional_credit_v1/g4_influence.json)

同一 `output_0` 场景的固定输入 Godot 复盘中，亲代取弹后在第 682 帧被抓，子代完成取弹、有效命中和分裂，于第 4,395 帧击败大型鼠王。两局分别重放各自原始输入，事件、帧与终局完全相同。整组 12 局由 3 胜升至 8 胜，S 从 84.33 降至 82.77，F、P、D 分别由 31.36、43.29、19.46 升至 63.51、68.54、36.35。这组轨迹显示了同一评分协议下的布局取舍。 [Godot 复盘](../../../04_PCG实验输出/diagnostics/phase4_regional_credit_v1/g3_parent_child_replay/paired_replays.json)

## 核验与工程预算

- 以 2 个工作进程独立重建 G0–G4，五代哈希一致。评价证据 SHA-256 为 `08306cd77ab949aeecf1ce5feeb604f08e4ebd9c5b968aa4ef887554c38a26eb`。 [重建输出](../../../04_PCG实验输出/diagnostics/phase4_regional_credit_v1/verify_g4_workers2.txt)
- 14 项单亲与算子回归、9 项 Viewer 回归通过。Streamlit AppTest 读取三组真值曲线，独立 HTML 同时显示累计 HV 和历史最高 Q。 [三组机器可读结果](../../../04_PCG实验输出/diagnostics/phase4_regional_credit_v1/g4_comparison.json) · [离线曲线](../../../04_PCG实验输出/diagnostics/phase4_regional_credit_v1/g4_curves.html)
- 候选复算只复用固定的两种原图参考点表，候选仍按本次几何调用 DepthmapX。探针实测 `comparison.json` SHA-256 逐字节一致，实际 CLI 调用由 20 减到 10。重复性试验登记两个状态的参考配方、CSV 哈希和来源证书，候选分析器仍会检查固定网格与几何配方。 [探针记录](../../../04_PCG实验输出/diagnostics/phase4_regional_credit_v1/reference_reuse_probe/probe.json)
- 地图初始组以预先生成的几何合法顺序登记。913、1643、2339 三个优化种子分别拥有不同的 G0，同种子的 B0/B1/C 共用该种 G0。调度器自动提交 G0–G8 共 648 次工程请求，并在 G8 门槛通过时自动续跑至各组 G20。 [几何登记](../../../04_PCG实验输出/diagnostics/phase4_regional_credit_v1/replication_geometry.json) · [运行矩阵](../../../04_PCG实验输出/diagnostics/phase4_regional_credit_v1/replication/registration.json)
- G8 判定要求至少两个种子优于 B0，配对增益中位数至少 0.005。G20 数值验收与拓扑、谱系和独立回放按改进计划执行。正式准入仍要求独立复核和 `preflight` 通过；本轮正式请求数为 0。 [预设工程门槛](PHASE4_EVOLUTION_IMPROVEMENT_PLAN.md)

首个重复性基准 `shell_credit_repl_913_b0_v1` 的 G0–G2 已在 2 个工作进程下重新生成并通过哈希核验。24 次请求实际包含 23 张已评价地图与 276 局 Godot，固定原图参考表没有重跑。 [新运行的重建输出](../../../04_PCG实验输出/diagnostics/phase4_regional_credit_v1/verify_replication_checkpoint_workers2.txt)

Seed 913 的 B0 与 B1 在 G1–G3 有 10 张各自实跑的相同布局。它们的 S/F/P/D、DepthmapX 汇总与每局 Godot 原始证据哈希一致，为今后复用跨组完全相同的实测布局提供了验证样本。 [独立重复计算核验](../../../04_PCG实验输出/diagnostics/phase4_regional_credit_v1/replication/equal_fresh_evidence_913.json)

## G8 重复性阶段的首组证据

| 优化种子 | 同组 G0 HV | G8 原 B | G8 区域收益 B1 | G8 随机 C | B1 相对 B0 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 913 | 0.149041 | 0.190776 | 0.178589 | 0.177546 | −0.012187 |

各组均为 72 次请求，完整评分分别为 68、71、53 次，累计无标签拓扑类分别为 12、9、20。B1 的几何失败和证据不足请求较少，拓扑覆盖缩小。在等随机键下，64 个子代位置有 54 个因亲代或布局变动而分岔。B0 的 `single-6-05` 单独贡献 0.007813，B1 相应位置从不同亲代生成区域重排，贡献为零。分岔效应与直接区域选择的作用须分别报告。 [Seed 913 完整归档对照](../../../04_PCG实验输出/diagnostics/phase4_regional_credit_v1/replication/pair_913_g08.json) · [谱系差异](../../../04_PCG实验输出/diagnostics/phase4_regional_credit_v1/replication/seed913_lineage_diagnostics.json) · [三种子最终复验](PHASE4_REGIONAL_REPLICATION.md)

## 本地恢复

使用有当前依赖的 Python，从 `03_PCG工程` 内执行同一条命令。调度器会跳过已提交的终点代，其余按已有运行登记恢复。后台进程仍在运行时只看日志，避免重复启动同一运行 ID。

```powershell
$python = 'D:/GODOT Prams/boss-level-pcg/evolution/.venv/Scripts/python.exe'
$archive = '../04_PCG实验输出/diagnostics/phase4_regional_credit_v1'
& $python -X utf8 -B -u tools/run_phase4_replication.py `
  --geometry "$archive/replication_geometry.json" `
  --g4 "$archive/g4_comparison.json" --workers 8 --continue-if-passed
```
