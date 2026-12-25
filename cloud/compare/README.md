# 车辆尺寸对比

[线上示例](https://47.118.61.79/fit-cloud/compare/#B09,F10,H10,A01) 复用自动套车登录和 web-platform 的站点导航。当前快照为 2026-12-22 入库的 121 辆车。长宽高来自模型外包框，可能包含后视镜和附件。轮廓采样约 4 mm，点选读数仅供估算。

## 构建与验证

在仓库根目录运行 python cloud/compare/build.py。输入为 output/parking/plan.json、output/parking/fast/profiles 下的车位 JSON，以及 blender/vehicle-library 下各车的 asset.json 和 side.webp。更新模型后先重新生成停车场计划和轮廓。输出在 output/parking/release 下。离线版 garbage-compare.html 内嵌照片，线上版按需获取 WebP。

运行 python cloud/compare/check.py 需要 Chrome、Playwright 和相邻 web-platform 项目 dist 中的 0.3.0-1f3c8359dae6 版导航。测试覆盖 1440、390、320 像素，包含同标签页切换链接、返回、详情关闭、焦点、CSV 和视图保持。

## ECS 发布记录

2026-12-22 更新 /opt/fit-cloud 的 service.py、index.html 和 compare_site。Gunicorn 主进程收到 HUP 后已更换工作进程。未修改 Nginx、共享导航、数据库及暂停标记。最终包 SHA-256 为 9ede9566c82aa53abf4dc1a9d2b6fd195a30bec65b53ee8df4556923e9107b8a。服务器已核对 before-compare-261222/v2.sha256 的 124 个文件。外网未登录返回 401。用户和管理员路由在独立 Flask 测试进程模拟身份验证通过，未用真实账号登录。

如需回滚，先在 /opt/fit-cloud 核对 v2.sha256，确认没有后续变更。用 before-compare-261222 中同名备份恢复 index.html 和 service.py，向 fit-cloud 的 Gunicorn 主进程发送 HUP。确认服务正常后将 compare_site 移入备份目录，再复查工作台和登录保护。

## 2026-12-22 交互改版 v3

基于 web-platform 组件包 v0.2.0 的样式快照 platform-0.2.0.css，配合业务样式 compare.css 一起内嵌。选车目录整行切换选择，独立详情按钮打开面板，对比表整行查看。桌面右侧、手机底部进出，支持减少动效。线上版检测到平台搜索时隐藏本页重复入口。

发布包 SHA-256 为 91abdfd97ee700a5bf0b3e320a0942374e542ec76f077f536fc058e55afeb40d。仅改 compare_site/index.html。平台检查、1440/390/320 交互和动效、离线版操作、服务器 124 项摘要和未登录 401 检查通过。身份测试使用独立模拟账号。回退本次改版时，先在 /opt/fit-cloud 校验 before-compare-261222/v3.sha256，确认无后续修改后用 before-compare-261222/v2.html 原子替换 compare_site/index.html，再校验 v2.sha256。

## 2026-12-22 三维浏览 v4

[四车预览](https://47.118.61.79/fit-cloud/compare/#B09,F10,H10,A01;3D;overlay;0) 会直接载入三维模式。默认二维入口不请求模型和 Three.js。进入 3D 后按选车结果加载，切回二维释放模型、控制器和 WebGL 渲染器。单车选择和镜头仅在当前页面生效。离线使用时将 blender/garbage-compare.html 与同级 garbage-models 目录一起复制，脚本封装使本地文件无需启动服务器。

### 导出与构建

在项目根目录执行以下 PowerShell 命令。需要 Blender 5.2、Node.js、Python、Chrome 和 Playwright。

~~~powershell
npm.cmd ci --prefix cloud/compare/viewer
$blender='C:\Program Files\Blender Foundation\Blender 5.2\blender.exe'
& $blender -b --factory-startup --disable-autoexec --python-exit-code 1 -P cloud/compare/viewer/export.py
node cloud/compare/viewer/verify.mjs
python cloud/compare/build.py
python cloud/compare/check3d.py
python cloud/compare/check.py
~~~

在 Blender 命令末尾加 -- B09 F10 可仅转换指定车位。输入来自 output/parking/plan.json，按文件摘要和车辆 ID 核验原车。缓存位于 output/parking/web3d，包含按车位命名的 GLB 与元数据。改动减面策略时同步提升 export.py 的 revision。构建会生成带内容摘要的文件名。release.zip 清单只包含当前车库版本，旧构建产物不要一并上传。新增车位或车型分组时同步检查 build.py 的数量断言和 service.py 的文件名规则。

GLB 使用米制、Y 向上、车长沿 X，保留几何与法线，使用 EXT_meshopt_compression 和 KHR_mesh_quantization。材质使用图例色，未导出贴图和原始材质。高面数车型使用二次减面，H10 和 H11 保留高精度以免丢失车顶附件。121 辆车经 glTF Validator 和 Three.js 解码检查，外包框最大偏差 12 mm。浏览时将显示网格缩放至原始外包框，始终用原始尺寸和轮廓做尺寸对比。

### 存储与部署

私有 OSS 前缀为 oss://vehicle-gallary/fit-cloud/compare/glb-v1/ 。本次上传 121 个 GLB，55,846,636 字节，逐一校验 ETag，匿名抽查返回 403。后续从本次发布包单独解压模型到空目录，并使用以下命令上传新增文件。

~~~powershell
ossutil cp ./models/ oss://vehicle-gallary/fit-cloud/compare/glb-v1/ --recursive --include "*.glb" --ignore-existing --region cn-hangzhou -e oss-cn-hangzhou.aliyuncs.com --acl private --content-type model/gltf-binary
~~~

网页从同源受登录保护的 ECS 副本取模型，OSS 用于保存和恢复。两端按内容摘要文件名对应。修改 OSS 不会自动发布。已登录用户能取得轻量模型文件。服务器未配置 OSS 密钥。

v4 包 SHA-256 为 2383ad21334051cac672a47b37bf22824b164494bd69af6ece9dd2ddae14ae95。服务热更新后核对 246 个文件，未登录页面、脚本和 GLB 均为 401。模拟用户和管理员请求全部三维资源通过。浏览器使用本地仿真导航和软件 WebGL，未在真实登录会话中操作。回退前在 /opt/fit-cloud 校验 before-compare-261222/v4.sha256，无后续变化时用 v3.html 和 v3.py 分别恢复 compare_site/index.html 和 service.py，向 fit-cloud 主进程发送 HUP，核对 v3.sha256。确认无旧页面依赖后将 compare_site/models 移入备份目录。

## v5 私有 OSS 直连已上线

当前部署与回退见 [OSS 直连](OSS.md)。v4 的同源模型副本已经清理，后续发布须先上传新增 GLB。

## 3D 快捷操作 v6

在 3D 模式下使用主键盘或小键盘 1 前视、3 侧视、7 顶视。按车库坐标 X 左右并排、Y 前后排列、Z 上下分层。从排列方向观察会遮挡后车，因此切换正交视角时如遇重合会自动调整排列。双击车身或单击选中后按句点键聚焦，保留角度并暂时隐藏其他车辆。未选择时句点键聚焦基准车。Home 恢复全部车辆并重置视角。搜索框、下拉框或弹窗操作时不响应全局快捷键。

线上变更仅涉及 compare_site/index.html 和 viewer-876bce1e75aebfb4.js。发布包 SHA-256 为 9d7c0a0c0a0db30daa03ea8973b6c8507579ee46eaed7a14d12914f4d973894c，已核对 before-compare-261222/v6.sha256。回退可恢复 v5.html，保留两个查看器脚本供已打开页面使用。check3d.py 覆盖快捷键、射线选车、聚焦返回与下载次数。

## v7 手机操作菜单与分行标注

手机端由工作台右上角「操作」打开车辆库和对比设置，保留导出、复制和外观入口。离线时使用页面自己的操作按钮。手机不在主视图显示纵向滚动目录。桌面保留左侧车辆库。分行对比使用统一比例和源模型外包框毫米数，括号为与第一辆车的差值。默认侧视标长、正视标宽、俯视标长宽，支持切换水平、垂直、两项和关闭。分享链接末尾可选 across、up、both 或 none。

发布包 SHA-256 为 df3236f96057a8dc215672463385b8f3d1b9a5fd0460d8ed496033d680fc00ca。仅替换 compare_site/index.html，核对 before-compare-261222/v7.sha256，恢复点为 v6.html。测试覆盖平台导航下的菜单、手机返回、选车、详情、设置、尺寸数值和分享状态。平台菜单适配依赖 .sx-more 和 .sx-content，更新平台时重跑 check.py 与 check3d.py。

## v8 三维快捷栏与图例选车

3D 顶部把手支持轻点选车、下拉预览图例、继续下拉到「松开选车」再释放打开车辆库。按住空格可预览，Enter 打开车辆库。底部显示、视角、视图菜单保留原有快捷键和右上角操作入口。check3d.py 覆盖触摸下拉、释放、深拉选车、鼠标选车、画布不变和切换快捷面板。已核对 before-compare-261222/v8.sha256，发布包摘要为 c5fceca24a183cdd39fad0bb413f7973939460baddfc868d94254a226bf42ad4，回退使用 v7.html，保留对应的查看器脚本。
 
## 材质预览 v14

从仓库根目录运行。Blender 5.2 和本机 Python 使用相同的 3.13 ABI，Pillow 用于读取打包底色图。先生成低模、高模和材质预览，再构建页面。测量脚本仅读取平面轮廓。

```powershell
$env:VEHICLE_PIL=python -c "import PIL,pathlib;print(pathlib.Path(PIL.__file__).parents[1])"
& $blender -b --factory-startup --disable-autoexec --python-exit-code 1 -P cloud/compare/viewer/export.py -- --material
python cloud/compare/build.py
python cloud/compare/check3d.py
```

材质版为独立 GLB，目标约 35 万面以内，按材质面积排序的依据是三角面数量。使用活动 UV、内嵌底色图与简化的金属度、粗糙度和玻璃效果。未烘焙复杂节点和法线贴图。关闭预览时恢复之前的对比几何。切换高低模也会退出相应车辆的预览。线上清单包含 363 个内容寻址对象，发布前先上传新增文件到既有私有 OSS 前缀，回滚备份为 before-compare-261222/v13-page 和 v13-models.json。
