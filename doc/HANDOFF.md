# 跨设备接棒

## 日常双击入口

两台电脑都要安装 Python 3.11+、Git、Windows OpenSSH 客户端，配置好 Qsync 和能免交互登录的 SSH 别名 `qnap-nas`。可用 `ssh -o BatchMode=yes qnap-nas pwd` 验证。脚本优先查找 uv 的本机 Python，随后尝试 py 和 python。

1. 保存文件后等 Qsync 完成，保持文件不变，双击根目录的 **一键收工同步.cmd** 或告诉 Codex “收工”。文件由 Qsync 传输。脚本在两端分别计算文件大小和 SHA-256，检查 Git 工作区及远端 main，在 NAS 项目目录的 `handoff/` 下新增收工记录并回读。记录包含设备名、时间、Git 提交、文件相对路径、大小、摘要和待核对状态，不含文件正文。
2. 到另一台电脑，等 Qsync 下载完成，再双击 **一键开工检查.cmd** 或说“开工”。脚本对照当前 NAS 和上一份收工记录。首次没有记录、上次仍有问题、发现多出或缺少的文件、同名内容不同、疑似冲突、Git 不一致时都会提示。历史收工记录保留。
3. 详细结果在 `output/handoff/<批次>/report.txt`。脚本不会自动保存、覆盖、删除文件、合并 Git 或上传改2。若检查失败，先查看报告里的具体错误。两台电脑应避免同时编辑，收工失败时请保留源机并在排除问题后重新收工。

Qsync 进程和编辑器窗口标题只能提供提示，不能证明队列已清空或所有文档已保存。清单核对范围不包含 Git 忽略的其他目录。下方手动基线用于迁移核验，日常收工不会改写它。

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

### 核对两端实际文件

已将 NAS 的 illustrator 配到本机 illustrator 的旧设备，可保留原配对。在确认项目根目录不存在 AI 且 illustrator 内已有母版时，在项目根目录运行一次 `New-Item -ItemType Junction -Path .\AI -Target (Resolve-Path .\illustrator).Path`。两个入口指向同一份文件，删除任一入口下的文件都会影响原件。不要再配对联接。若两个目录各有独立母版，先保留两份并核对。

保存并停止编辑，等待 Qsync 完成。在已配置 SSH 别名 qnap-nas 的电脑上，用 Python 3.11 以上运行以下命令。NAS 在本机磁盘上计算哈希，网络只回传清单。每次检测使用新文件名。

~~~powershell
$stamp = Get-Date -Format yyyyMMdd-HHmmss
python -X utf8 scripts/tools/compare_qsync.py "output/handoff/$stamp.sha256" --nas
~~~

没有 SSH 时，两台电脑分别省略 `--nas` 生成清单，将两份清单放到同一台电脑，再运行 `python -X utf8 scripts/tools/compare_qsync.py output/handoff/A.sha256 output/handoff/B.sha256 --reuse`。本机安装了 uv 时可用 `& (uv python find)` 替代 python。

此检查按相对路径和 SHA-256 比对两个目录，包含备份、缓存和临时稿，跳过 Qsync 内部目录、NAS 缩略图和系统桌面文件。返回 0 表示清单一致。出现差异时核对仅一端存在的文件，内容冲突时另存两份再决定保留版本。只在两台电脑 Git 提交及工作区也一致、两份清单对应同一批保存内容时交接。隐藏的 .bak 目录要单独检查，不能用刷新旧清单代替补齐文件。

### 更新生产源文件基线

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
