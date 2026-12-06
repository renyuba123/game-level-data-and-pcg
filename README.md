# 游戏空间设计微专业

整理日期：2026-11-26。按案例与研究项目查找文件。

| 目录 | 放什么 | 常用入口 |
|---|---|---|
| [00_课程说明](00_课程说明/README.md) | 目录规则、文件索引、本次移动与校验记录 | [完整文件索引](00_课程说明/文件索引.csv) |
| [01_案例研究](01_案例研究/README.md) | 圣保罗大教堂、燕云十六声·天京渡案例汇报 | 各案例文件夹内的 PPTX |
| [02_鼠王关研究](02_鼠王关研究/README.md) | CAD、AI、Depthmap、录像、五局数据与分析图 | [五局成果](02_鼠王关研究/outputs/README.md) |
| [03_PCG工程](03_PCG工程/README.md) | Godot / PCG 主工程、配置、代码、报告与 Viewer 索引 | [当前进度](03_PCG工程/PROGRESS.md) |
| [04_PCG实验输出](04_PCG实验输出/README.md) | 每次进化实验、战斗诊断、检查输出与日志 | [实验索引.csv](04_PCG实验输出/实验索引.csv) |

常用文件：

- 当前地图：`02_鼠王关研究/source/cad/鼠王关.dwg`、`鼠王关.dxf`。
- 当前空间句法源：`02_鼠王关研究/source/depthmap/shuwang.graph`。
- 五份原始路线 AI：`02_鼠王关研究/source/illustrator/`。
- 每局修改版 AI、SVG、PNG、QA：`02_鼠王关研究/outputs/ratking_run-00N/`。
- PCG 主工程：`03_PCG工程/`，开发进度以其中 `PLANS.md`、`PROGRESS.md` 为准。
- 每次实验结果：`04_PCG实验输出/runs/<run_id>/`；按 [实验索引.csv](04_PCG实验输出/实验索引.csv) 查找，当前为 B 组 `shell_sampling_focused_g20_v1`。

文件名、run_id 与原始材料保留；本次移动清单和文本修改前备份在 `00_课程说明/整理记录/2026-11-26/`。实验输出的逐文件迁移来源见 [04_PCG实验输出/迁移记录.json](04_PCG实验输出/迁移记录.json)。



## PCG 单一来源

PCG 代码直接读取 `02_鼠王关研究/source/` 和 `02_鼠王关研究/maps/ratking/shuwang/`。此前暂存的根部 `shuwang.graph`、`鼠王关.dxf`、`maps/` 兼容副本已在首次上传确认后删除，仓库中只保留 `02_鼠王关研究/` 一份当前版本；历史路径仅在整理记录与历史说明中保留。
