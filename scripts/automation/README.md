# 自动套车工作台

从项目根目录双击 `自动套车.cmd`，或在该目录运行 `python -X utf8 scripts/automation/server.py`，浏览器打开 http://127.0.0.1:8765/ 。关闭浏览器不会停止队列。等待正在运行的任务结束再关闭服务窗口。服务仅监听本机，不向外发布。

已在 Windows、Python 3.13、Blender 5.2.1 验证。外部 Python 依赖可用 `python -m pip install -r scripts/automation/requirements.txt` 安装。Blender 使用自带 Python。可用环境变量 BLENDER_EXE 指定可执行文件，否则搜索 PATH 和标准安装目录。

## 使用

1. 首次打开会扫描模型和版型。更新模型、版型或相邻 all_cars_data 的 A0 数据后点「一键同步资料库」。默认采用 US 全量表，A0 版本和文件哈希随导出索引保留。索引缓存在 output/automation/catalog.json。
2. 在「3D 模型管理」搜索车型，点击整行或按 Enter 查看候选和完整信息。核对代际、版本、驾驶室、货箱及含镜宽度口径。非候选车型可粘贴 A0 的 DIMENSION-ID。先保存车型，再勾选多份通用与定制图纸、缝纫 SVG。两种登记独立，保存时只修改已勾选变动的列表，可恢复自动关联。已关联图纸不等于已有可运行的 SVG。确认保存在 config/automation/catalog_links.json。输入改变时检查失效提示。
3. 勾选一辆或多辆车。「使用各车关联版型」只接受唯一关联或已确认的版本。勾选左栏版型会切换为手动试套，所有已选车与所有已选版型逐一组合，最多 200 组。切换过滤条件时保留勾选。试套不会修改关联。历史、试验、防冰雹和存在冲突的版型不做默认普通版。预检只检查结构，不能代替模拟。
4. 车头默认朝世界坐标 -Y，长轴 X 的对象先转到 Y。若前后方向相反，单独选中相同方向的一组，勾选反转再运行。原始 collection 工程和已有 Resize 排列不变。
5. 点「开始套车」。任务逐个启动后台 Blender，自动追加单车、居中落地、移除副本上的原车碰撞，运行 200_collision_exterior.py 并选择「模拟折叠」。碰撞壳上的镜位收至接近同侧轮拱外沿，保留局部支撑。选择独立外壳后调用 000_svg_to_cloth.py 的默认参数。外壳绑定不正确时禁止烘焙。metrics.json 中 mirror_cells 为零时请看图确认镜位。
6. 「套车任务」可取消排队项目、查看日志、下载工程和六视图。中断任务标记失败，重启后继续尚未开始的任务。每个子进程限时一小时。失败项目保留目录，修复后重新提交。
7. 首页「套车任务」默认展示最近完成的任务。搜索车辆、版型或任务编号，按状态过滤，点选任务即可直接查看 301 六视图、前后及左右下摆离地中位数和日志。点击图幅放大，按 Esc 关闭。手机端横滑任务列表切换。新任务通过后台 303 使用原工程末帧，左视图保留工程材质并透显 60% 车身，另五个视角输出网格、缝线和下摆。图集兼容 301.svg。导出失败会标记任务失败，错误见 run.log。
8. 通过任务工具栏的「打开模型库总目录」「打开版型文件夹」在运行 Simulator 的 Windows 电脑上打开 blender/vehicle-library 或 SVG/缝纫版型。更多菜单和版型图管理也提供 PDF 图纸、AI 母版入口。网页只能按固定目录标识发起请求。

输出目录为 output/simulation/automation/任务编号。task.json 记录模型与版型，result.blend 已重开核验烘焙缓存，metrics.json 的下摆值是对应顶点组距整车最低点的中位数（mm）。truck.npz 和 cover.npz 是导出视图所用的末帧网格。车身外部纹理不打包。图中后视镜允许露出。完成仅代表计算成功，未判定穿模、松紧、约束释放或实车适配。未对接 F1 发布。

## 单车模型库与新模型

- [3D 模型管理](http://127.0.0.1:8765/#models) 支持搜索标准名称、旧名、永久 ID 和 DIMENSION-ID。[未关联车型](http://127.0.0.1:8765/#pending) 只看尚未匹配的车。[车型与规格待核](http://127.0.0.1:8765/#review) 还包括自动匹配中需要检查的皮卡及存在模型提示的车。点击每行或详情栏的「打开所在目录」，可在 Windows 资源管理器打开该车 .blend 所在目录。点行查看网格、来源、规格依据和候选，核对后选择规格并保存车型。侧栏外点击或按 Esc 返回。
- 打开「＋ Sketchfab 导入」，粘贴模型详情网址、输入车型年，搜索美国 A0 的目标车型并选择对应版本。皮卡需区分驾驶室和斗长。工作台调用已安装的 [Sketchfab 官方 Blender 插件](https://github.com/sketchfab/blender-plugin) 1.8.0，在后台独立 Blender 进程中使用插件已有登录状态。登录失效时在 Blender 插件中登录。网页无需填写密钥。
- 导入仅支持官方可下载的静态自包含 GLB，下载包上限 1 GiB。glTF 压缩包仅保留原文件。源文件、作者、许可和原始 SHA256 在 blender/vehicle-sources/模型UID。请按实际用途核对许可。模型目录的 asset.json 记录原始尺寸、缩放、旋转、移除部件、来源与候选规格。重复 UID 或相同几何指纹会阻止重复入库。变化过大的宽高和动态网格需另行处理。
- 工具依据长轴转正，调用 resize_vehicle.py 等比调整车长、居中、落地并保存，重开核对后生成预览。侧视图应为车头向左。方向不符可在试套时反转。新导入的建议待确认，核对外廓、轮子、附件、版本和年份后保存。车长已被人为校准，不能单独证明车型身份。其他市场线索仅供查证。
- 单车目录名和 Object 的 model_asset_id 一致，每个目录只有一个 .blend，文件名与对象名初始一致。原 collection 保留。一个模型对应多个旧对象时，origins 保存旧 ID、旧名和源文件。复制或搬运需完整保留目录及 asset.json。修改主文件会触发内容哈希校验，请在副本试验。保存车型只更改工作台关联和查询库，内嵌字段记录导入时的初始建议。
- 备份 blender/vehicle-library、blender/vehicle-sources、blender/collection 和 config/automation。保留有用的历史任务。单车目录和运行输出未纳入 Git。同步会校验主文件和 A0 发布资料，保留失效提示，缺失基线项目会拒绝刷新。
- output/automation/车型库 有全部车型、未关联车型、车型与规格待核、未入库对象、旧模型对应五份 CSV 和 vehicles.sqlite。SQLite 的 vehicle 为本地 A0 快照，asset 为单车，origin 承接旧标识，links 区分 automatic、confirmed、suggested，linked 仅返回自动或人工匹配。按年段命中后仍需核实际模型年份，多个资产可关联到同一车型规格。

```sql
SELECT dimension_id, model_asset_id, object_name, file, state
FROM linked
WHERE dimension_id = 'Mercedes-Benz S-Class Maybach Sedan 2021-2026 US';
```

### 本次迁移

2026-12-19 依据 US A0 20261217_11 组建。原 124 个可用对象按几何指纹合并为 119 份，另保留 Universal Cover Lab 的 Explorer 参考件。2022 年 [Mercedes-Benz Maybach](https://sketchfab.com/3d-models/mercedes-benz-maybach-2022-979f37a878f04b2a8d888b62ea6027e9) 由 [mpgs.studio](https://sketchfab.com/mpgs.studio) 发布，标注 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)。导入副本去掉两个辅助网格，合并整车、旋转、校准至 5469 mm、居中并落地，生成预览与试套图。仅对该来源文件的已核实 SHA256 使用这一排除规则。实测模型文件与旧 2021 年车身的几何指纹不同。两者使用同一 A0 尺寸记录，保留独立 ID。



## 资料同步与复核

点击「一键同步资料库」重新扫描项目目录，读取相邻 all_cars_data 已发布的 A0 和 F0。输入只读，确认留在本项目。刷新时使用完整目录的当前内容与哈希，忽略历史文件的时间先后。仅字节相同的同步冲突副本可与对应主文件合并。不同内容的多版、测试版及缺少证据的专车图交由人工选择。

| 对象 | 来源 | 处理 |
|---|---|---|
| 3D 模型 | blender/vehicle-library | 按永久 ID、单车清单和文件 SHA256 定位，运行时复查网格。旧工程仅作来源和旧任务输入 |
| 版型图 | F0 版型登记、F0 的 data/pdf 及本地 PDF | 按文件 SHA256 校验预览。额外本地版型 PDF 单列。无对应文件的暂定登记只显示元数据 |
| 缝纫版型 | SVG/缝纫版型 下全部 SVG | 保留变更时间、当前版本与历史候选。按车关联可运行多份 SVG |
| 六视图 | output/simulation/automation/任务编号/301.svg | 303 六视图图集，点击可放大，历史 job.json 只读，新任务用 task.json |

在「3D 模型管理」依次筛选车型待核、缝纫候选和图纸候选。下载待核清单按首要处理事项排序，完整待办保留在同一行。单车库使用入库规格和 A0 当前行核对。旧集合扫描的车名和驾驶室规则见 registry.py。宽高异常提示、皮卡长度推定的货箱和配置简写仍需复核。暂定防冰雹图纸不作为普通版型。缺失图纸或 SVG 的车辆需要补资料，无需强制绑定其他版本。

## 测试

- `python -m pytest tests/unit -q`
- 服务运行时可用安装了 Playwright 的 Python 执行 `python tests/automation/workbench_smoke.py`。使用本机 Chrome，检查现有 F-150 和 PKL_HAIL 的选择、详情、键盘、任务六视图和窄屏布局，不写入关联或提交任务。