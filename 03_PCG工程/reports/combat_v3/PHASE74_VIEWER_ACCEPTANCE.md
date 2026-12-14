# Phase 7.4 · 真实遗传对照 Viewer 验收

[本机直达](http://127.0.0.1:8503/?workspace=multiscale&study=phase73) · 服务关闭后从 03_PCG工程 双击 Open Viewer.cmd，选择「多尺度空间进化 → 真实遗传对照」。也可在工程目录使用 PowerShell 执行以下命令。

```powershell
& '..\.tools\viewer\Scripts\python.exe' -B -m full_pcg.viewer.launch --port 8503 --no-browser
```

## 证据来源

仅读取 04_PCG实验输出/runs/phase73_coarse_v1。加载时核对登记快照、三个 verified 文件、压缩档案哈希、各布局内容哈希、代号与真实父链、评分状态及累计前沿。使用阶段 7.3 的独立盒并集算法校验 HV。不启动生成、战斗、Depthmap 或学习。全量遥测仍只在本地。页面使用登记配置，不随以后修改 configs/phase73_search.json 改变。

- 总览提供三组 HV、逐代完整率、可切换坐标轴的四维前沿投影、几何产出、同构类、计算量、配置及按槽位顺序统计的算子贡献。
- 逐代谱系复用原分支排布、避让、平面缩略图、同尺度并排与差集组件。可看本代请求、当前种群、当代或累计前沿和累计档案。选择节点后展示原始请求、父链及逐步分差。菱形始终指最终前沿，节点说明另标截止代的累计前沿身份。点击树上节点会返回累计档案并清除尺度筛选，避免因筛选看不到目标。
- 保留失败节点，机制拒绝的平面只作几何证据。没有合法几何时不使用亲代平面代替。

## 浏览器实测

使用既有 Viewer 环境启动 8503，健康检查返回 ok。Playwright 本机 Chrome 会话 pcg74 的检查脚本和树截图保存在 04_PCG实验输出/diagnostics/phase74/output/playwright/。首次快速切换时 Plotly 读到了未初始化完成的 pandas.Series。多尺度模块先完成表格依赖导入后，新页面直接访问和往返历史标签均正常。一次自动化点击误中图表 G0 刻度，改为定位单选组后重验。历史谱系默认显示建筑级 7.2b，检查采用该版本的“连续链亲代”控件。

|检查|实测结果|
|---|---|
|三组切换、G0–G3|12 种组合各显示 8、16、24、32 个实际节点|
|HV 曲线、最终投影|末值 0.161924570、0.188249496、0.211649661，点数 11、10、10|
|点击图标|C-1-02 无合法子图，C-3-06 机制拒绝，C-1-04 缺证，C-3-00 有完整四轴|
|跨代与地图|initial-03 → C-1-01 → C-3-00，直接亲代与子代并排各 28 条绘图序列，叠加 31 条。两图 X 范围相同（−0.919843 到 34.1316535），Z 范围相同（−10.4617555 到 15.120739），等比例轴锁定|
|历史兼容|切换几何变异、混合变异谱系、10 图 120 局 Nav4 对照及雷达图，再回到新结果，无页面异常|

## 自动回归

```powershell
$env:RATKING_VIEWER_TEST_ARCHIVE=(Resolve-Path '../04_PCG实验输出/runs/shell_draft_pilot_v1').Path
$env:RATKING_SINGLE_PARENT_TEST_ARCHIVE=(Resolve-Path '../04_PCG实验输出/runs/shell_single_parent_v3').Path
& '../.tools/viewer/Scripts/python.exe' -B -m unittest full_pcg.test_evolution73 full_pcg.test_multiscale_viewer full_pcg.test_evolution_viewer
```

14 项通过，无跳过。新测覆盖三个组全部截止代、真实父边数、所有可用平面和差集面积。完整报告见 [多尺度遗传研究](PHASE73_COARSE_EVOLUTION.md)。本次展示不代表已证明长期收敛或已具备正式评价准入。恢复重大里程碑更新规则。
