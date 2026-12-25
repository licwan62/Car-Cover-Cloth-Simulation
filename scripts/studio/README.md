# 单车套版与商品渲染

双击项目根目录的「指定版型套车渲染.cmd」，先选单车库的 .blend，再选缝纫 SVG。把单个 SVG 拖到启动器上时，默认使用 2022 Mercedes-Benz S-Class Maybach Sedan。每次只处理指定的一对输入。程序在本地独立启动 Blender，没有网络请求，也不向 ECS 建单。

需要 Python 3.11+、Blender 5.2 与项目原有自动化运行环境。可用 BLENDER_EXE 指定程序路径。示例从仓库根目录执行。

新烘焙使用「模拟折叠」碰撞壳。识别到一对外后视镜时，镜壳向内收至接近同侧轮拱外沿。原车网格保留展开的后视镜，可能露出车衣。复用旧缓存会沿用原碰撞结果。

```powershell
python -X utf8 scripts/studio/fit.py --model "blender/vehicle-library/m-6e12c94bff37f63e5449/2022 Mercedes-Benz S-Class Maybach Sedan.blend" --svg "SVG/缝纫版型/三厢/3XXL_0915_sewing.svg"
```

输入车辆需通过 asset.json 和单车几何校验。版型需要项目缝纫语义，含闭合 PANEL、配对 S 编号和 HEM 下摆。普通插画 SVG 不适用。脚本沿用 200 碰撞代理与 000 套车流程，纯牛津布采用统一弯曲设置。带有 firm / soft 分片标记的防冰雹罩保留 EVA 刚度分组和加强缝合。物理模拟有 15 帧，新建模拟默认采用 35 mm 目标网格，旧缓存保持原网格。材质与缝合参数用于视觉试样，未通过实物布料标定。

| 参数 | 效果 |
| --- | --- |
| --check | 在启动 Blender 前检查文件、单车 SHA 及版型结构 |
| --baked "…/result.blend" | 复用同一车型、几何、SVG 和方向的缓存，只调整商品图 |
| --white | 白底棚拍，默认灰底 |
| --tape-mm 23 | 调整蓝色包边的名义宽度 |
| --eva-bend 16 | 灰色泡沫缝边相对基准值 20 的抗弯倍数，范围 1–16。默认末帧缝边抗弯 320，向内 200 mm 逐渐降至大面值（crisp 为 75.2，soft 为 65）。旧缓存需重新烘焙才会应用 V37 |
| --edge-mm 35 | 新模拟目标网格间距，可选 30、35、40、50 mm。分片重构版型保留原 SVG 的针位，仅加密内部。每点质量按间距平方缩放 |
| --drape crisp | 牛津布默认硬挺，末帧抗弯 32、剪切 125。soft 使用原柔软参数 20 和 65。复用时自动读取缓存设定 |
| --triangles 1 | 给牛津布叠加可调的三角形折面。取值 0–2。单独设为 0 可直接查看纯物理结果 |
| --oxford graphite | 默认石墨灰牛津布，silver 为亮银、black 为黑色 |
| --smooth 0 | 默认不松弛展示网格 |
| --creases 0 | EVA 收纳压痕、纵向折线和局部折角的显示强度，范围 0–2 |
| --gathers 0 | 牛津布下摆、轮拱附近的附加收褶强度，范围 0–2 |
| --angle 48 --elevation 8 | 相机方位角及俯角，方位角 0 为左侧，90 为正前 |
| --reverse | 车辆模型首尾反转，需重新烘焙 |
| --no-reflectors | 去掉为参考图增加的反光三角装饰 |
| --width 2400 --samples 64 | 调节像素及 Cycles 采样，试图可用 1280 和 16 |
| --device CPU | 强制 CPU 渲染，默认优先使用 OptiX |

## 输出

结果保存在 output/studio 下独立的时间戳目录。result.blend 保留碰撞外壳、布料求解和烘焙缓存。复用缓存时仍在原位置，路径写在 report.json 的 physics 中。hero.blend 为可编辑的影棚展示场景，hero.png 为成图，report.json 含指纹、原始针位间距、下摆高度和模型来源。

展示网格会合拢针位、柔化表面，并在车身副本上使用可关闭的遮罩，只保留下半部可见。默认在模拟末帧合拢针位，通过 Catmull-Clark 细分插值后对牛津布增加形态键。选中 01 | Fitted textile，进入物体数据属性的形态键面板。Oxford | Triangle folds 控制收尖分叉的三角褶，Oxford | Crease memory 控制硬挺模式下的残余折印。后者取末段四个采样帧中沿法线的最大局部弯折，超过阈值后保留部分变形。这是展示近似，未建立材料屈服、永久形变或撕裂模型。防冰雹罩还提供 EVA | Storage folds 形态键，用于单独调整上片的收纳折痕。三个滑块归零可查看细分后的物理基底。要核对原顶点，请单独指定 --triangles 0，此时除针位合拢外保留原布面。report.json 中 render.solver_only 为 true 时仅使用物理褶皱。明确将 smooth、creases 或 gathers 设为正值会切换到旧版展示加工模式，叠加厚度、细分及选定修饰。牛津布采用内嵌 2 × 2 织纹，用局部粗糙度变化控制褶峰反光。参考了 [MH 涂层牛津布](https://www.mh-chine.com/products/210d-pu-coated-waterproof-oxford-fabric) 与 [Paskal 布样资料](https://www.paskal.com.au/media/productattach/p/a/paskal_210d.420d_spec_sheet.pdf)。渲染参数仍需用实物校准。

版型的 data-fabric 标记决定材料。只对含 EVA 的拼缝做蓝色包边。牛津布之间使用同色针脚（银灰为双排，黑色为单排），包括纯牛津布罩。程序逐条比对原始 SVG 裁片和模拟网格的相邻面，将结果写入 report.json 的 render.plain_seams 和 render.blue_binding。反光标、滚边、表面厚度和附加折痕不参与下摆与间隙测量。评估物理间隙或穿模时打开 result.blend，商品图不能用于确认适配。

示例模型由 mpgs.studio 制作。[原始模型](https://sketchfab.com/3d-models/mercedes-benz-maybach-2022-979f37a878f04b2a8d888b62ea6027e9) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)。示例已调整比例、材料与展示可见范围，并增加模拟车罩和布光。

## S5 防冰雹罩

使用单车默认值 2022 Maybach 的示例命令如下。

```powershell
python -X utf8 scripts/studio/fit.py --svg "SVG/缝纫版型/S5_HAIL-成品_sewing.svg" --width 2600 --samples 64 --angle 52 --elevation 10 --tape-mm 21 --edge-mm 35 --eva-bend 16 --oxford silver
```

S5 上的实心反光三角为可选渲染装饰。更换材质标记后重新烘焙。纯牛津布旧缓存不能替代 EVA 分片缓存。
