# Phase 6.8.2f 新版 Boss 导航实机验收记录

**验收暂停，完成 0/5 个机制场景。** 第一次启动 `root-01/gate_5` 时，Godot 4.7.2 无法推断验收脚本中 `reverse` 的类型，未进入场景，机制帧为 0。这次启动按冻结方案计入预算。错误出在新验收脚本加载阶段，当前证据无法判断新版 Boss 是否能实际过门。[启动失败证据](../../../04_PCG实验输出/learning/phase68_navigation_acceptance_v1/startup_failure.json)

## 结果与预算

| 冻结场景 | 状态 |
| --- | --- |
| root-01 `gate_5` · 原卡点 | 1 次启动，脚本解析失败，0 帧。 |
| root-02 `gate_7` · 挤身与 through | 待执行。 |
| root-03 `gate_5` · 普通门 | 待执行。 |
| root-02 `gate_2` · break | 待执行。 |
| root-02 `gate_5` · window | 待执行。 |

已使用 **1/5 次** Godot 启动，剩 4 次。DepthmapX、完整战斗评价、遗传进化和 PCGRL 训练各为 0。执行器按首个失败即归档并停止的规则退出，五个场景的输入及各自 240 帧上限已登记。原始引擎日志、请求和启动收据留在 `raw/root-01_gate_5/`。[冻结登记](../../../04_PCG实验输出/learning/phase68_navigation_acceptance_v1/registration.json) · [预算与验收状态](../../../04_PCG实验输出/learning/phase68_navigation_acceptance_v1/mechanism_check.json)

## 已修正与已验证

已将验收工具中决定胶囊扫掠方向的局部变量显式声明为 `bool`。原失败脚本可通过逆转这一行修改逐字节重建，并与冻结的脚本 SHA-256 匹配。新版导航实现文件、三张布局包、战斗设置、评分及旧评价器的文件均通过变更前校验。本次修正尚待引擎复验。[验收脚本](../../full_pcg/godot/navigation_v2/acceptance.gd#L121)

Phase 6 Python 环境中的 `python -X utf8 -B -m learning_pcg.pcgrl.v2.navigation_acceptance verify` 已核对失败记录与预算，无需启动 Godot。另有 38 项既有离线回归通过。机制、评价与训练准入均为关闭状态。

## 继续验收的条件

完整执行原定五个场景还需五次启动，其中四次可用原预算。申请补充 **1 次**，累计启动上限为 **6 次**，每场仍至多 **240 帧**。获得批准后单独登记修正后的测试脚本哈希，保留已消耗的预算和原失败证据，先验收 root-01 原卡点。五个场景均通过后再制定新版战斗评价的小规模重测方案。[实机验收矩阵](PHASE68_NAVIGATION_FIX.md#3-下一轮待批准的验证预算)
