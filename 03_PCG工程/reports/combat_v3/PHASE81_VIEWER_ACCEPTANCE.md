# Phase 8.1 · 真实遗传对照 Viewer 验收

原多尺度空间进化工作区 → 真实遗传对照 → 实验档案。可直接打开 [G8 配对](http://127.0.0.1:8503/?workspace=multiscale&study=phase81) 或 [历史 G3](http://127.0.0.1:8503/?workspace=multiscale&study=phase73)。仅在归档完整并独立核验后接入。各组独立谱系，G8 最终统计与按截止代的视图分别标示。未来实验通过新配置和新登记运行，不在此更改历史。

从 03_PCG工程 启动本机服务。浏览器验收使用 Chrome 与 Playwright CLI。

```powershell
& '..\.tools\viewer\Scripts\python.exe' -B -m full_pcg.viewer.launch --port 8503 --no-browser
$env:RATKING_VIEWER_TEST_ARCHIVE=(Resolve-Path '../04_PCG实验输出/runs/shell_draft_pilot_v1').Path
$env:RATKING_SINGLE_PARENT_TEST_ARCHIVE=(Resolve-Path '../04_PCG实验输出/runs/shell_single_parent_v3').Path
& '..\.tools\viewer\Scripts\python.exe' -B -m unittest full_pcg.test_evolution73 full_pcg.test_multiscale_viewer full_pcg.test_evolution_viewer full_pcg.test_evolution81
```

## 实机记录

|检查|结果|
|---|---|
|四个视图|分别切换 7212027、7212028 的 B 和 C，逐个检查 G0–8 共 36 个组合。节点从 8 到 72，每代增加 8，ID 不串组。每次读取页面实际 Plotly 末值与复算差均低于 1e-10。|
|配对曲线|7212027 的 B / C 为 0.189155341 / 0.215036449，7212028 为 0.187218220 / 0.198975057。C−B 末值 0.025881108 与 0.011756836。第二个种子的 G8 累计前沿 B 21 点、C 16 点。|
|实际点击|7212028 C 的 C-1-04 未生成平面、C-1-05 机制拒绝、C-1-00 缺证。分别点击节点，显示对应警示。选择“大 → 中 → 中 → 小”后定位到 C-8-03，再点击 C-1-01 返回完整谱系。首次在重绘时打开下拉菜单超时，等待页面稳定后重新选择成功。|
|几何|C-8-03 直接亲代为 C-6-07。两图 X 范围约 −1.394 至 34.132，Z 范围 −9.980 至 16.225，均等比例锁轴。并排和叠加均有真实平面。Q 68.35，D 26.61。|
|历史兼容|切换历史 G3，读回 A/B/C 末值 0.161924570、0.188249496、0.211649661，C-3-00 血缘 initial-03 → C-1-01 → C-3-00。返回 G8 无页面异常。|

设定两个历史路径后，Viewer 回归 15 项全部通过，无跳过。新增测试覆盖四组实际图档与差集面积、每一代配对值、完整和失败状态、实际父边后缀。截图保留在本机 04_PCG实验输出/diagnostics/phase81/output/playwright/，含 overview.png、summary.png、tree.png、pair.png 和 overlay.png。截图不替代原始证书。恢复重大里程碑更新规则。

## 最终离线回归

在登记环境执行，以下 37 项通过，无跳过。覆盖 Genome V1/V2、混合继承、形态约束、调度、缓存、断点、失败隔离、配对、谱系、学习数据。调度回归中的模拟槽位在独立临时目录，不写回真实实验。最后两个只读命令分别验证 36 份代档及 225 份不同子代证书。197 份通过机制门槛，28 份拒绝。证书去重计数与按请求统计的完整评分率分母不同。

```powershell
$env:PYTHONPATH=(Resolve-Path '../04_PCG实验输出/dependencies/phase73_py313').Path
$env:PYTHONHASHSEED='0'
$env:OPENBLAS_NUM_THREADS='1'
$py='D:\GODOT Prams\boss-level-pcg\evolution\.venv\Scripts\python.exe'
& $py -B -m unittest full_pcg.test_shell_genome full_pcg.test_shell_genome_v2 full_pcg.test_mixed_shell full_pcg.test_constrained_mutation full_pcg.test_phase73_dispatch full_pcg.test_phase73_integrity full_pcg.test_phase73_report full_pcg.test_phase73_run full_pcg.test_phase73_schedule full_pcg.test_phase81 full_pcg.test_phase81_offline full_pcg.test_phase81_learning
& $py -B -m full_pcg.phase81_bundle
& $py -B -m full_pcg.phase81_receipts
```
