# Godot 批测和回放的导航就绪验证

## 定位

使用历史 B 组 `single-18-02` 的布局、相同固定输入、`near_1_-1`、Map Size 1.5 和 Godot 4.7.2／60 Hz。原入口在地图创建后强制更新导航，等待两个物理帧即开始战斗。

| 开局探针 | 重复数 | 第一步有 Boss 路径 | 第一步 Boss 开始水平移动 |
| --- | ---: | ---: | ---: |
| 原固定等待 | 20 | 2 | 2 |
| 等待导航确实可查询 | 12 | 12 | 12 |

原入口的 18 次未启动移动都在导航迭代 1，路径为空。迭代到 2 后出现可查询路径。记录可对照 `physics_position`、Boss 速度、路径和物理步长。曾尝试等待时逐帧强制同步，有一次在 120 帧内没满足就绪条件。最终采用首次强制更新，此后只查询并等待自然完成。

## 生产入口和复跑

将就绪检查放在批测和固定输入回放共用的 `ReplayCombatLevel`。两张导航图均返回出生点查询对应的导航区之后才消费第一个战斗输入。五秒内未就绪时明确失败，停止并记录系统错误。战斗数值、模型、评分公式、正式请求数保持原口径。本次修复范围为批测与回放，既有归档继续保留原运行和源码指纹。

- 两次新自动批测中，场景 110／112 的完整原始对局文件分别逐字节一致，两局均二阶段击杀，耗时 34.767／70.100 秒。
- 对新录制的 2,086／4,206 帧各固定回放一次，状态、事件和终局全相等。
- 对两份旧输入各重放四次，每组哈希一致，分别保存 2,739／2,157 帧，均击杀。复跑使用就绪后的统一起点，历史文件不会因旧版首帧延迟而被替换。
- `python -B -m unittest discover -s combat_pcg -t .` 的 66 项测试通过。B 布局仍有引擎报告的导航边合并警告。现有证据支持上述开局偏差已消除，没有覆盖所有地图的导航几何。

原始探针、批测、回放和脚本位于 `F:\大学作业\游戏空间设计微专业\04_PCG实验输出\diagnostics\phase4_cross_map_tactics_v1`。留在 `startup_validation/summary.json` 的 SHA-256 为 `3765003cbeda0a5cc5a5857de1e185a661e0547c35115e8de1f35499e826db16`。

```powershell
Set-Location 'D:\GODOT Prams\boss-level-pcg'
$python = '.\evolution\.venv\Scripts\python.exe'
$godot = 'D:\steam\steamapps\common\Godot Engine\godot.windows.opt.tools.64.exe'
$archive = 'F:\大学作业\游戏空间设计微专业\04_PCG实验输出\diagnostics\phase4_cross_map_tactics_v1'
$invoke = "import runpy,sys; runpy.run_path(sys.argv.pop(1), run_name='__main__')"
& $python -X utf8 -B -c $invoke (Join-Path $archive 'check_startup.py') $godot
```
