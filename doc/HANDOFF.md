# 跨设备接棒

## 文件归属

| 内容 | 同步方式 | 新设备位置 |
| --- | --- | --- |
| 代码、测试、说明、配置、PDF、SVG（含示例与视图） | GitHub main | 保留仓库目录结构 |
| Illustrator 母版和同目录工作文件 | Qsync 的 /Projects/Car Cover Cloth Simulation/illustrator | AI |
| Blender 主场景、模型库、贴图与相邻文件 | Qsync 的 /Projects/Car Cover Cloth Simulation/blender | blender |
| 车型数据和原始登记资料 | 单独恢复 all_cars_data | 与本仓库同级 |
| 模拟队列、结果、渲染试验 | 本地 output、rendered | 需要保留时单独归档 |

只配对 AI 和 blender 两个子目录。NAS 的 illustrator 映射到本地 AI，仓库内小写 illustrator 目录只有说明。不要配对整个仓库、.git、PDF 或 SVG。旧设备若曾由 Git 跟踪 blender 内的文件，先备份并暂停该设备 Qsync，在新目录检出并确认资产完整后再接入，避免拉取删除记录时让 NAS 同步删除。

生产图纸保存到 PDF/、SVG/。SVG/缝纫版型 参与自动套车索引。PDF/归档 和 SVG/归档 保存迁移时仅在配对目录中找到的图纸副本，按来源保留路径。后续在 AI 或 blender 里生成的图纸需要另存到 PDF 或 SVG 后提交。源目录不由 Git 扫描。配置中的 config/automation/catalog_links.json 是人工确认结果，生成后应提交。output/automation/catalog.json 可重新生成。

## 源设备交班

1. 保存并关闭正在编辑的母版、工程，等待自动套车任务完成。检查 Qsync 两个配对均已同步，无冲突、无待上传项。保留源设备副本直到新设备通过检查。
2. 当母版或场景有变化时，在项目根目录执行以下命令。只在确认源文件完整的设备上使用 --snapshot，检查清单差异，尤其注意意外删除。

~~~powershell
python -X utf8 scripts/tools/check_qsync.py --snapshot
git status --short
git diff -- doc/qsync.sha256
~~~

3. 选择本次变更的脚本、图纸、配置与清单一同提交并推送。记录 git rev-parse HEAD。若修改 Blender 的 001 至 004 流程脚本，提交前运行 python scripts/tools/build_svg_to_cloth.py 同步 000 内嵌副本。
4. 独立确认同级 all_cars_data 的发布数据已保存。自动套车需要 pipeline.json、lib/node_paths.py、A0 与 F0 的清单和实际输出、F0 的 data/pdf。2026-12-19 源机读取的 US A0 版本为 20261217_11，F0 为 20261216_02。外部项目的本地改动需要在该项目单独处理。

## 新设备恢复

建议使用 Windows、Python 3.13 和 Blender 5.2。建议放在较短路径下。部分视图的文件名较长，以下命令仅为新仓库启用 Git 长路径支持。已有项目请先保护本地改动，在仓库内执行 git config core.longpaths true。

~~~powershell
git clone --config core.longpaths=true --depth 1 https://github.com/licwan62/Car-Cover-Cloth-Simulation.git "Car Cover Cloth Simulation"
Set-Location "Car Cover Cloth Simulation"
git rev-parse HEAD
New-Item -ItemType Directory -Force -Path AI,blender,output/simulation,output/debug,output/reports | Out-Null
python -m pip install -r scripts/automation/requirements.txt -r web/requirements.txt pytest playwright
python -m playwright install chromium
python web/deploy/prepare_assets.py
~~~

核对提交号，再按上表连接 Qsync，等待完整下载。仅在新设备执行无参数校验。脚本读取 AI、blender 下的 .ai 与 .blend 文件（含 AI/.bak 的老版母版），以及 blender 下 textures、vehicle-library 和 vehicle-sources 的附件，按相对路径和 SHA-256 对比 doc/qsync.sha256。缺失、新增、不同都会返回非零。检查差异来源，勿直接刷新基线。其他附件仍需核对 Qsync 状态及 Blender 外部文件报告。

~~~powershell
python -X utf8 scripts/tools/check_qsync.py
git status --short
python -m pytest -q tests/unit tests/web
~~~

- Blender 在偏好设置的文件路径 → 脚本目录中加入本机项目的 scripts，保存并重启。按需设置 BLENDER_EXE。打开 Truck Cover Lab、Universal Cover Lab 和 CustomCoverLab，检查「车衣工具」、关联库与缺失文件，特别是 collection/pickup.blend。
- 恢复同级 all_cars_data 后运行 自动套车.cmd，点击「一键同步资料库」并核对车型、版型、PDF 与人工关联。选已知车型试跑一组，确认能导出视图。详见[工作台说明](../scripts/automation/README.md)。
- AI 处理需要 Illustrator。桌面 PLT 导出需要 CorelDRAW。AI 辅助缝合通过 配置AI缝合.pyw 重新配置或设置 OPENAI_API_KEY，勿复制旧机 DPAPI 凭据。Sketchfab 下载需单独安装并登录对应插件。
- Web 画板测试需要上面安装的 Playwright Chromium 和前端依赖。Web PLT 导出需要 pdftops 和 pstoedit。详见[部署说明](../web/README.md)。

校验清单只能证明两端所读文件是否一致，不能替代 NAS 备份。不要在两台设备同时编辑同一母版或工程。
