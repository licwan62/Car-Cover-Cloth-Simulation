# Car Cover Cloth Simulation

[跨设备接棒与校验](doc/HANDOFF.md) · GitHub 同步代码、PDF 和 SVG，Qsync 同步 AI 与 blender。

基于 Illustrator 二维版型与 Blender 车辆模型的车罩适配验证项目。当前重点是几何、缝线和模拟流程的稳定性，不是渲染质量。

## 目录

```text
config/                 可版本化的布料、模拟和 Fit 阈值
AI/                     Illustrator 母版，按车型类别归档
PDF/                    PDF 图纸，按车型类别归档
SVG/原始版型/           Illustrator 导出的裁片，保留车型与版本目录
SVG/缝纫版型/           含 PANEL、SEAM、HEM 的缝纫版型
SVG/示例/               脚本与测试共用的参考版型
SVG/视图/               Blender 导出的三视图、六视图与八视图 SVG
SVG/备份/               带 .bak、.001 后缀的 SVG 历史备份
optimize_svg.py         从 AI 或三片式 SVG 生成精简的缝纫 SVG
blender/                车辆和模拟场景（不存放脚本）
scripts/blender/        Blender 脚本，按阶段编号（Text Editor 中手动运行）
scripts/blender/config_driven/  读取 config/ 的同阶段脚本
scripts/modules/        共享 Python 模块（Blender 通过 Script Directories 自动搜索）
scripts/tools/          仓库维护工具（普通 Python 运行，不在 Blender 中运行）
scripts/illustrator/    Illustrator 自动化模块
output/                 模拟、报告和调试产物
tests/unit/             不依赖 Blender 的单元测试
tests/blender/          需要用 blender --background 运行的检查脚本
doc/AGENT.md            完整设计依据
```

## 优化裁片 SVG

在项目根目录运行以下命令。无参数时弹出文件选择窗口，也可以指定文件或目录。

遇到无法确定的缝线，双击 [手动配对.pyw](手动配对.pyw) 打开图形编辑器。左键选 A，右键选 B，按 Enter 配对。保存后同版型会自动复用。[操作与校验说明](scripts/illustrator/README.md#本地配对与规则复用)

```powershell
python optimize_svg.py
python optimize_svg.py "SVG/示例/Dodge Challenger 495-125 (+12).svg"
python optimize_svg.py "SVG/原始版型/三厢" --no-overwrite
```

单文件导出时弹出「另存为」，默认打开 `SVG/缝纫版型/`。批量处理时只选择一次输出目录，
保留项目输入的车型子目录。命令行可用 `--output-dir` 直接指定导出根目录。脚本从三片裁片重建缝线和下摆，
合并重复的线型属性，辅助标注和视图图片不进入输出。已有同名输出默认更新，
`--no-overwrite` 可保护已有结果。单文件可用 `-o` 指定输出位置。
SVG 输入只需 Python 3.9 或更高版本，AI 输入还需要 Windows 和 Adobe Illustrator。

归档的 Blender 视图已内嵌图片。Blender 导出脚本仍按场景位置生成 SVG 和配套 PNG。

## Blender 脚本目录设置

多个 Blender 版本共用同一份项目脚本，每个版本只需设置一次：

1. 打开 **Edit → Preferences → File Paths → Script Directories**，点击 **Add**，
   目录填写 `D:\Licheng\Repo\Car Cover Cloth Simulation\scripts`（项目的
   `scripts` 目录，不是 `scripts\blender`）；
2. 保存 Preferences 并**重启 Blender**。

重启后，打开任意 `.blend`，从 **3D 视图顶部 → 车衣工具** 选择操作。
首行 **SVG 一键生成车衣** 可直接运行完整流程。其余工具按用途分组。

在物体模式选中多辆整车或碰撞壳，打开 **SVG 一键生成车衣**，保留 **多选时批量套车**
和 **仅碰撞当前车体**，选择一份 `_sewing.svg`。每辆车会生成一件独立车衣，
整车和对应碰撞壳同时选中只生成一件。生成后选中全部新车衣，活动车身对应的车衣优先。
批量模式跳过尺寸不匹配的物体，不会改套其他未选车辆。关闭批量选项可恢复单车流程。

SVG 导入默认开启 **快速预览（10 帧，34 步）**，下摆牵引和收口稍弱，车身碰撞间距为 13 mm。
关闭快速预览可使用原 15 帧复核档。勾选 **生成后自动烘焙** 再确认导入，
脚本会逐件烘焙本次生成的车衣，完成后停在末帧。此选项默认关闭。

第一次检查版型位置时，可以关闭 **整圈下摆加强下拉** 跳过预模拟。确认后选中这些车衣，
通过 **布料配置 → 设置布料与车顶固定** 重新开启并从起始帧播放。已有烘焙需先释放。
自动防滑只作用在实际探到车顶的位置，货斗上方的顶片可以自由下垂。
查看[导入耗时及皮卡顶片剖面对照](doc/SVG导入与车顶防滑实测-20261218.md)。

防冰雹罩根据灰色泡沫片的缝线位置分配硬度，缝边向内 200 mm 逐渐变软，
让转角有支撑、前挡和机盖处能自然下垂。混合车罩的模拟顶点质量提高 20%。
左右侧片的下摆牵引权重通常降低 24%。开启 **整圈下摆加强下拉** 后，前后片根据碰撞壳下方
的可用空间向内收，目标行程最多 160 mm。

V38 对前片短、后片长且中片纵向余量有限的防冰雹罩，利用 **车顶柔性防滑** 向前送布，
让下摆先下降再收进保险杠下方。此时两侧牵引权重只降低 8%，减少前挡下缘的悬空。
保留 **加强拼片缝合** 和 **整圈下摆加强下拉**，
关闭 **快速预览**，重新设置布料，从第 1 帧连续播放到第 15 帧。
对象属性 `cloth_front_wrap` 标明是否启用了这项调整。核对前后包底时也要检查前挡下缘
间隙和中片拉伸。模拟中的弹簧可以拉伸布面，包底成功不代表实物有足够余量。

| 子菜单 | 功能 |
| --- | --- |
| 尺寸修改 | 合并车身并按真实车长缩放，可选居中落地 |
| 碰撞体 | 生成车身外包络碰撞体 |
| 裁片与缝合 | 修复边界、重新划分网格、从 SVG 或顶点组生成缝线 |
| 布料配置 | 设置布料与车顶固定、应用配置版布料预设 |
| 车衣标记 | 后视镜、充电口、车门线、车牌、反光条、下摆卡扣、三角标记和图纸标记 |
| 导出视图 | 300 三视图、301 六视图、302 当前视图、303 批量六视图 |
| 场景管理 | 按尺寸排列物体、将集合拆分为场景 |

点击 **导出视图 → 300 三视图** 或 **301 六视图** 后，选择父目录。SVG 图集和配套 PNG
会一起写入以活动物体命名的子目录，可在文件选择器中修改「子目录名」。

**套车检查** 默认对含 Cloth 修改器或标准 HEM 顶点组的车衣启用。选中车衣作为活动物体，
保留整车网格可见，停在需要检查的帧。如果同位置有多辆车，优先使用已关联的车身，
其次使用共同选中的车身。请核对图集中的车名。局部视图中也要同时显示车衣和整车。

- 300 查看左侧、车头和车尾。301 增加右侧、左前俯视和右后仰视。302 沿当前取景导出局部细节。
- 300 和 301 的左侧图用 Cycles 渲染当前帧车衣材质，与同一正交投影的车身叠加。
  「左侧车身透显」默认 60%，调高便于看后视镜外壳和门缝，调低便于看布料。
  耳位、车门线等彩色标记保留较高不透明度。未着色的车衣不会自动补画标记。
  左侧图用于对照投影位置，其余视图用于检查网格、下摆和拼接。
- 灰色为车身，线稿来自当前帧的车衣网格。顶点到车身三角面的最近距离从青色（≤10 mm）
  渐变至紫色（≥150 mm）。距离无正负，无法单独判断穿模。货斗等空腔上方也可能显示紫色。
- 白色描边的玫红线表示顶片与侧片相接，深蓝线表示顶片内部或侧片内部的拼接。
  未分类的成对缝线用紫红色。两边尚未合拢时，暗红短线表示模拟中的缝合连接。
  图例按缝线编号统计配对数量。SVG 中保留编号和对应裁片名，未配对的顶点组不画缝线。
- 橙线为实际下摆边。高度范围来自 HEM_LEFT、HEM_RIGHT、HEM_TOP_FRONT、HEM_TOP_REAR，
  相对车身网格最低点计算。若车身缺少轮胎，这个基准可能高于实际地面。
- 三个导出窗口均可取消「导出后打开目录」。关闭「套车检查」可导出普通三视图、
  视口六视图或材质图。套车检查依赖同目录的 `_fit_views.py` 和 Blender 图形界面。

**导出视图 → 302 当前视图** 关闭套车检查后使用 Cycles
渲染当前视图里的材质。正交视图沿用当前方向、平移和缩放，相机视图采用相机画框。
从透视视图启动时，以活动物体中心深度处的取景范围转为正交投影。SVG 画布以毫米
记录投影的实际大小，打印时选 100%。图中内嵌透明 PNG，默认目标 72 DPI、
最长边 2048 像素，材质模式默认最多 8 次自适应采样并降噪。像素上限仅影响清晰度。

开发时用外部编辑器修改 `scripts/blender/` 下的源码，保存后再点一次菜单即可运行新版。
新增的独立脚本会在下次展开菜单时出现在「其他脚本」中。切换工程也使用同一份源码；正在运行的
操作使用启动时的代码。已有工程若曾在 Text Editor 里单独改过脚本，先把需要保留的
改动合并到仓库，以后统一从菜单运行。菜单入口本身在 `scripts/startup/car_cover_tools.py`，
修改入口后，在 Blender 5.2 中按 **F3 → 重载脚本** 或重启 Blender。

### 303 批量六视图

在 Blender 5.2 中暂停播放、切回物体模式，打开 **车衣工具 → 导出视图 → 303 批量六视图**。

1. 选择 **当前场景** 或 **整个工程**。列表显示带 Cloth 修改器或标准 HEM 下摆组的网格，排除碰撞体。每行显示场景与帧号。相同布料出现在多个场景时按场景分别处理。
2. 逐个勾选或全选。只导出名称包含 HAIL 的布料时，输入 `HAIL`，点 **仅选匹配项**。搜索忽略大小写。**加选匹配项** 可累加多个关键词的结果，清空搜索词不会取消勾选。确认已勾选数量后点 **导出…**。
3. 选择导出帧、父目录、已有输出处理方式及画质，点 **开始后台导出**。每件默认生成 `布料名_车体名_第15帧.zip` 这样的压缩包，内含同名目录、`SIX_VIEWS.svg` 和 6 张 PNG。取消 **每件压缩为 ZIP** 可直接输出目录。重名布料会加上场景名，非法字符与过长名称会做安全处理。优先使用绑定的原车，旧碰撞壳按重叠情况核对车体。无法唯一匹配时，名称中的车体部分写作「仅布料」，图中省略车身距离和下摆高度。
4. 在 **3D 视图顶部** 查看进度、取消，或再次打开 303 查看详情。完成提示可打开结果和报告。每批的 `.cc_batch/时间戳/progress.json` 记录逐件场景、帧、车体、匹配依据、耗时、结果和错误，旁边有后台日志。

| 导出帧 | 取帧方式 |
| --- | --- |
| 各场景动画末帧（默认） | 使用每个场景的动画结束帧，例如 15 或 30。 |
| 各场景当前帧 | 直接提取各场景当前求值的网格，保留当前形态和子帧。 |
| 各布料模拟末帧 | 按 Cloth 缓存结束帧取值。有多个启用的 Cloth 时取最早结束帧，无启用的 Cloth 时使用动画末帧。 |
| 指定帧 | 为本批所有布料输入同一整数帧号。 |

**跳过已有** 为默认值，按包含帧号和格式的完整名称检查。同一布料和车体的不同帧可保存在同一个父目录。中断后可重选同一批继续。**替换已有** 在图集和输出包校验通过后替换同名结果，旧版保存在该批的 `previous/` 下。

保持源 Blender 打开，避免切帧、编辑待处理对象或打开另一个工程。当前帧只复制单件求值网格。跨帧时，输出盘需要能容纳一份未压缩的临时工程副本，批次正常结束或取消时会清理。生成快照时主窗口可能短暂停顿。后台只加载目标场景，已烘焙的布料直接取帧，未烘焙的布料从缓存起点逐帧求解。切换到目标帧后会重新匹配车体。使用外部或磁盘布料缓存的场景请先定位到目标帧，再选「各场景当前帧」。

后台每次启动一个独立 Blender，使用两个渲染线程和 GPU 绘图。单件失败或超过设定的后台时限会记录原因并继续。取消保留已完成结果。

### 合并重复车身网格

在物体模式打开 **3D 视图顶部 → 性能优化 → 合并重复车身网格并另存…**。选择保存位置，
默认文件名为 `原工程名_共享车身.blend`。当前未保存的编辑会进入副本，原窗口继续编辑原工程。
已打开的 Blender 5.2 可以按 **F3 → 重载脚本** 加载新菜单。

默认检查所有场景中名称相同或带 Blender 数字后缀的静态网格副本。工具比对基础网格、
属性和材质，只合并一致的网格。车衣、碰撞体、形态键和链接资产等会跳过。要限制范围，
可先多选车身，再在保存窗口勾选「仅处理选中的车身」。如果一个网格还被未选中的对象使用，
该网格会跳过。对象仍可独立移动；编辑模式下修改共享的网格会同步到关联车身。

保存窗口确认后，Blender 先在目标磁盘创建临时快照，再由独立后台进程生成、重开并核对副本。
目标磁盘需要容纳一份未压缩的工程快照和一份压缩副本；完成后会提示合并数量和文件位置。

| 位置 | 用法 |
| --- | --- |
| `scripts/blender/*.py` | 在「车衣工具」中运行；000 完整流程也从磁盘读取 001、002、003 |
| `scripts/blender/config_driven/*.py` | 在对应子菜单选择带「配置版」的操作，读取项目共享模块和 `config/*.json` |
| `scripts/modules/project_config.py`、`seam_naming.py` | 共享模块，由 Blender 自动搜索，不要直接运行 |

`config_driven` 脚本通过 `project_config` 定位项目根目录和 `config/`，不依赖
Text Editor 中的 `__file__`（Blender 会把它设为 `<blend 路径>\<文本名>`）。未添加
Script Directory 时从 Text Editor 运行会报 `project_config not found`。命令行运行
`blender --python scripts/blender/config_driven/<脚本>.py` 即使使用
`--factory-startup`（不加载 Preferences）也能根据脚本路径找到 `scripts/modules`。

Script Directories 支持多个目录，需要 Blender 3.6 及以上；本项目当前在
Blender 5.2.1 验证。可在待测版本中运行以下检查（不修改已保存的 Preferences）：

```powershell
blender --background --factory-startup --python-exit-code 1 --python tests/blender/check_script_directories.py
```

## 当前 Blender 脚本

可从 Blender 的「车衣工具」菜单按以下顺序执行。

文件名前缀与 `.blend` 中 Text 块的阶段编号一致：`0xx` 主流程、`1xx` 标记、
`2xx` 碰撞体、`3xx` 导出；`config_driven/` 中的脚本沿用对应阶段的编号。

- 一键流程：`000_svg_to_cloth.py` 选择语义 SVG，依次完成导入、`001_remesh`、
  `002_sew_from_svg` 和 `003_cloth_setup`。
- 分步流程：`config_driven/000_repair_boundary.py` 修复开放边界 →
  `001_remesh.py` 生成约 50 mm 的约束 Delaunay Cloth Mesh →
  `002_sew_from_svg.py` 按语义 Sewing ID 生成 Loose Edge →
  `003_cloth_setup.py`（或配置版 `config_driven/003_cloth_setup.py`，应用
  `Oxford_210D_SmoothDrape_V2`）。
- `100_marks.py` 设置耳位、充电口、车门线和车牌开口，`101_reflective_strips.py`、
  `102_hem_buckles.py`、`103_triangle_marks.py` 分别设置反光条、下摆卡扣和三角标记。
- 碰撞体：`200_collision_exterior.py` 生成外包络 Collision。
- 导出脚本包括 `300_export_three_views.py`、`301_export_six_views.py`、`302_export_current_view.py` 和 `303_batch_six_views.py`。

完整清单见 [scripts/blender/README.md](scripts/blender/README.md)。几何脚本会直接修改当前 Blender 场景；请在副本场景中先验证。

## 配置

- `config/cloth/oxford_210d.json`：布料、碰撞、自碰撞和 Pin 参数。
- `config/simulation.json`：网格、边界修复、Sewing 与分阶段模拟设置。
- `config/fit_thresholds.json`：Fit 指标定义和已校准阈值。

`SmoothDrape_V2` 针对 50 mm 三角网格减少细密碎褶：降低面内压缩/剪切刚度，提高弯曲阻尼，并启用仅影响显示法线的 Shade Smooth。重新应用预设后必须删除旧 Cloth Bake 再模拟。

Self-contained Blender scripts are in `scripts/blender/`. The V28 cloth preset samples free drape, then ramps per-vertex soft pin springs during frames 45-65 toward one shared HEM height and holds through frame 75. Clear the Cloth bake before setup and replay from Scene Start. See [Blender instructions](scripts/blender/README.md).

展开辅助力采用 `frame_change_pre` 调度；Sewing、后摆 Shape Key 与 Pin 强度使用持久化 Driver，避免逐帧改写 Cloth 设置而中断 Bake。两者都不创建 Action，兼容 Blender 5.x 的分层动画和依赖图。

V11 的第 30 帧仍带弱展开力和 `PIN_ROOF`，并非完全无约束的 Fit 平衡；数值 Fit 分析应另行把展开 sustain 设为 0，并关闭持续屋顶 Pin。

所有长度配置均显式使用 `_mm` 后缀；Blender 脚本内部按 `1 BU = 1 m` 换算。

## Sewing 命名

新数据使用 `Sewing ID + Panel`，例如：

```text
S001_TOP
S001_LEFT
S001_TOP_A
S001_TOP_B
S001_LEFT_A
S001_LEFT_B
```

同一 Sewing ID 必须恰好对应两个 Panel。`A`、`B` 标记用于强制 `A → A`、`B → B`，不再用空间距离猜测缝合方向。旧工程的 `SEAM_TOP_LEFT` 命名暂由 `simulation.json` 中的显式配对兼容。

## 从 Illustrator 图层自动标记

1. 在同一画板的 `Panels` 层画裁片，`Deco` 层画三角，`Dimension` 或 `Dimensions` 层放尺寸。图层名不区分大小写。红色半圆可放在上述任一标记层。
2. 用 `optimize_svg.py` 或「手动配对」从 AI 成品画板或带图层的 SVG 生成缝纫 SVG。例如 S3 选择第 2 页。旧版导出的文件可能不含标记，需要重新导出。
3. 在 Blender 用 **车衣工具 → SVG 一键生成车衣**。已有同版型车衣可在物体模式选中，使用 **车衣工具 → 车衣标记 → 从缝纫 SVG 读取图纸标记…**，无需重算落罩。早期三片式车衣若未保留平面坐标，需要重新生成一次。

单个等边三角为白色实心，同心的大小三角形成空心，重复轮廓只计一次。半圆按图纸直径和描边宽度显示为红色。左右侧片按各自的平面位置对称补齐，已画的位置优先。标记覆盖缝线，空心处保留缝线。尺寸数字和箭头只供定位，默认数字单位为厘米，标注也可写 mm。

位置和大小取自原图，能匹配到尺寸线时校正毫米以内的导出误差。图纸标记和手动三角可互相替换，读取图纸不会覆盖手动工具的默认设置。没有标记图层的缝纫 SVG 保持原有流程。

## 车衣标记的默认值

**车衣工具 → 车衣标记** 下的常规标记、反光条、下摆卡扣和三角标记各自记住上一次成功应用的设置。
换车衣、打开其他工程或重启同版本 Blender 后，仍优先使用该工具最近一次的设置。
取消弹窗或所有选中物体都应用失败时保留原设置。多选时只要有一件成功，就记住这组参数。

设置保存在 Blender 用户配置目录下的 `car_cover_marks/`。每件车衣仍在自定义属性中保留各自的参数。
本机尚无该工具的历史时，弹窗先读活动车衣的记录，缺失项使用下文的初始值。

## 车罩标记（100_marks.py）

### 标记内容

`100_marks.py` 合并了原 `100_mirror_marks.py`、`101_door_marks.py`、
`102_plate_marks.py`。运行后弹出一个“车罩标记”窗口，四类标记各有开关；
关闭的标记会在确定时被移除，其余标记重新生成：

| 标记 | 形状 | 默认值 |
| --- | --- | --- |
| 后视镜耳位（左右各一） | 半椭圆，直边在下 | 外接矩形中心距车头 1600 mm、距底部 1020 mm；宽 430 mm（直边长）、高 300 mm（直边到顶点） |
| 充电口（单侧） | 矩形 | 中心距车尾 340 mm、距底部 820 mm；180 × 160 mm |
| 车门线（左右） | 竖线 | 距车头 1800 mm，线宽 30 mm |
| 车牌开孔（`PANEL_TOP`） | 矩形 | 前后端净距 300 mm；440 × 140 mm |

后视镜耳位下方会生成 Text 对象 `<Cloth 名> Mirror Label L/R`（集合 `CC Mark Labels`；
每个场景各用一个，名称已被其他场景占用时改为 `CC Mark Labels (<场景名>)`，
旧版本跨场景共用的集合会在运行时拆开），
内容为全部标记参数，如 `MIRROR L  X 1600  Y 1020 / W 430 x H 300 mm  FLAT BOTTOM /
CHARGE PANEL_LEFT  REAR X 340  Y 820 / … / DOOR … / PLATES … / FRONT AXIS -Y`；
窗口中耳位设置下方也实时显示同样的信息。定位信息同时写入 Cloth 对象的自定义属性
`cc_mirror_marker_*`，完整窗口参数保存在 `cc_marks_config`。

标记是叠加在材质上的逐像素形状（面角属性 `cc_mark_<kind>` + 共享 CC mark
overlay 代码块），边缘精确并随布料变形，Solid 视图（Color = Texture）也可见；
不增加顶点、面、质量、碰撞、缝线或约束。标签是在当前帧放置的独立物体，
不随布料变形。Solid 视图中一个面只显示一种标记，标记重叠处以渲染结果为准。

Model X 场景中车辆长度方向是 Blender 的 Y 轴，车头朝 `-Y`，车辆横向是 X
轴。版型的二维 `x` 映射到 Blender Y，`y` 映射到 Blender Z。

### 配置版

[config_driven/100_mirror_marks.py](scripts/blender/config_driven/100_mirror_marks.py)
沿用常规标记弹窗上次确认的耳位与充电口参数。没有历史时读取 `config/simulation.json` 的
`mirror_markers` 段。此入口只更新耳位与充电口，保留车门线和车牌标记。

```text
config_driven/100_mirror_marks.py
  -> 读取常规标记的上次设置，首次从 config/simulation.json 取值
  -> apply_mirror_markers(config=CONFIG)

100_marks.py
  -> 按上次设置、活动车衣记录、内嵌 MARKS_CONFIG 的顺序取值
  -> apply_marks(config=窗口参数)
```

`mirror_markers.mirror` 可选 `flat_edge`（`BOTTOM`/`TOP`）和 `label`
（是否生成定位标签；标签列出该 Cloth 上全部标记参数：后视镜、充电口、
车门线、车牌开孔与车头方向，关闭的标记显示 OFF）。修改 `simulation.json` 不会改变独立版窗口默认值，
初始值在 `100_marks.py` 顶部的 `MARKS_CONFIG`。

### 正确运行方式

1. 切换到车罩已经完成落车的最终比较帧；
2. 选择一个或多个 Cloth 对象，所有选中的 Cloth 使用同一组参数；
3. 运行配置版或独立版；独立版需在弹窗确认参数；
4. 使用 Material Preview，或在 Solid 模式把 Color 设置为 Texture 查看。

当前帧尚未落罩、车头轴配置错误或目标范围内没有布料面时，脚本会停止并报错，
且不会只更新一部分标记；批量时出错的物体保持不变并给出警告，其余物体照常标记。

## 下摆卡扣（102_hem_buckles.py）

落罩后在物体模式选中车衣，点击 **车衣工具 → 车衣标记 → 设置下摆卡扣…**。
前、中、后三处可分别设置中心距车头的百分比、距车头或车尾的毫米数，以及底边距下摆的距离、宽和高。
默认前卡扣距车头 750 mm，中卡扣距车头为侧片投影长度的 54%，后卡扣距车尾 750 mm。三个标记均宽 150 mm、高 125 mm，底边贴下摆。
确认后左右侧片同步更新。多选时使用同一组设置。
首次沿用反光条或车衣标记的车头方向，默认 -Y。下摆取附近 HEM 的平均高度，缺少 HEM 时使用侧片最低点。

## 反光条标记（101_reflective_strips.py）

运行后弹出“反光条标记”窗口，可同时生成**车头反光条**和**车尾反光条**，两条各有开关、
各自设置参数和颜色（默认橙色），定位点为反光条中心：

| 参数（每条单独设置） | 含义 |
| --- | --- |
| 版片 | `PANEL_LEFT`、`PANEL_RIGHT` 或左右两侧 |
| 方向 | 横向：长边沿车身前后；竖向：长边竖直 |
| 中心距车头 / 中心距车尾 | 车头反光条量到该侧版片车头端，车尾反光条量到车尾端 (mm) |
| 中心距 hem | 中心高于该版片 hem 的距离 (mm)；hem 高度取反光条附近 `HEM`/`HEM_*` 顶点落罩后的平均 Z，hem 不水平时随之变化；版片没有 HEM 顶点时取版片最低点 |
| 长 / 宽 | 默认 250 × 50 mm |
| 颜色 | 默认橙色 |

反光条使用同一套 CC mark overlay（标记类型 `reflective_front`、`reflective_rear`），
与 `100_marks.py` 的标记互不覆盖；第一版的单条 `reflective` 标记会在下次运行时移除。
参数保存在 Cloth 的 `cc_reflective_config`，定位记录写入
`cc_reflective_marker_front_*` / `cc_reflective_marker_rear_*`。任一反光条超出版片前后范围、
低于 hem 或超出版片顶部时报错，该物体保持不变。运行方式同上：落罩帧、选择 Cloth、运行脚本、确认参数。

## 三角标记（103_triangle_marks.py）

落罩后在物体模式选中车衣，点击 **车衣工具 → 车衣标记 → 设置三角标记…**。
三角形尖端朝上，用**最上顶点**定位。首次使用时，顶点在所在裁片的水平中点。
脚本在顶点正上方沿实际拼缝插值，垂直向下量取设定距离。左右侧片分别测量。
三组标记各自可开关、调色和修改尺寸，关闭后确认会移除对应贴图。

| 位置 | 首次尺寸 | 缝线到顶点的初始距离 |
| --- | --- | --- |
| 前部白色空心三角 | 外边长 220 mm，粗细 40 mm | 顶片与前端片的横缝下方 150 mm |
| 后部白色空心三角 | 外边长 220 mm，粗细 40 mm | 顶片与后端片的横缝下方 100 mm |
| 侧片白色实心三角，默认左右两侧，可选单侧 | 边长 90 mm | 上下侧片拼缝下方 100 mm |

水平偏移以裁片中点为零，前后端片正对该端向右为正，侧片向车尾为正。
粗细从外边垂直向内量，需小于外边长的 `1 / (2√3)`。改变边长时最上顶点保持不动。
脚本依据缝合编号匹配拼缝。多段端片按启用的缝线焊接修改器处理连接处。
如果当前帧定位失败且已有烘焙，脚本会尝试在烘焙末帧定位，完成后恢复原帧。
若缺少对应横缝、贴图确实超出布料或粗细无效，该件车衣保持原样。
可关闭缺少参考缝线的标记后再应用其余标记。

首次从旧版升级时保留开关、颜色和尺寸，定位按上表初始化，之后继续沿用上次成功应用的参数。
参数保存在车衣的 `cc_triangle_config`。脚本复用同目录的 `101_reflective_strips.py`。

## 验证

在项目根目录执行：

```powershell
python -m unittest discover -s tests/unit -v
python -m compileall scripts tests
```

Blender 检查（`--factory-startup`，不修改已保存的 Preferences 和场景）：

```powershell
blender --background --factory-startup --python-exit-code 1 --python tests/blender/check_script_directories.py
blender --background --factory-startup --python-exit-code 1 --python tests/blender/check_collision_exterior.py
blender --background --factory-startup --python-exit-code 1 --python tests/blender/check_triangle_marks.py
```

完整目标、物理原则和开发优先级见 [PROJECT_STARTUP.md](PROJECT_STARTUP.md)。

## 自动套车工作台

双击项目根目录的 [自动套车.cmd](自动套车.cmd) 即可启动本地工作台。支持按永久 ID 管理单车 .blend、从 Sketchfab 网址导入、关联 A0 车型与缝纫 SVG、批量烘焙、任务内查看 301 六视图和打开本地资料目录。详见[使用说明](scripts/automation/README.md)。
