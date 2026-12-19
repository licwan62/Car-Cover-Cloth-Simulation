# 自动套车工作台 · 增量同步与 301 导出

[线上工作台](https://47.118.61.79/fit-cloud/) · [F1 图库](https://47.118.61.79/car/custom-analysis.html#fits)

自动套车暂停。ECS 不接受新烘焙单，旧工作站轮询返回空。当前 Windows 执行端 cloud/relay.py 只处理增量同步和已有烘焙工程的 301 导出。原本机工作台仍在 http://127.0.0.1:8765/ ，原目录及 Sketchfab 登录均保留。

## 操作

1. 新车先在本机单车库入库，版型放在 SVG/缝纫版型。审核员在 ECS 点「同步新增模型与版型」。工作站扫描、验证指纹、比较清单，只上传新增或变更的模型资料、缩略图和版型资料。同步不会删除旧条目，不上传 .blend 或 SVG 原稿。A0 或引擎基线变化时拒绝更新，需要单独复核基线。资料发生变化的模型需重新审核。
2. 在「历史试套」打开已有记录，点「用 301 导出六视图」。工作站复制现存 result.blend，调用 scripts/automation/atlas301.py 和 scripts/blender/301_export_six_views.py，检查原 SVG 嵌入的六张图与六个 PNG 一致，逐张校验回传。新任务不使用网格图兜底。历史缩略图仍保留旧版标识。支持重试，上传中断后复用已收到的视角。原始 SVG 在 output/fit-release/exports301 下按任务和尝试次数保存。
3. 在「模型审核」核对年款、驾驶室、货箱、使用权及 DIMENSION-ID，记录审核依据。F1 实时解析单年配置。回到「任务队列」核对六个视角和下摆后点「审核通过并写入 F1」。当前账号调用 F1 的上传、解析和创建接口，成功后写回图库案例 ID。网络故障用原审核账号重试。相同请求复用上传和案例。缺少原几何或版型指纹的历史记录只展示，不能自动绑定。历史 SVG 与 F0 的 PDF 不直接等同，未核对的图纸关系不自动建立。实车验证仍需单独记录。
4. 当前为单机，需 Windows 图形会话。登录后从项目根目录运行 powershell -File cloud/start.ps1。设备凭据位于用户目录 .fit-station，不能提交或上传。保留 output/fit-release 下的运行资料。frozen 使用 b25bc9e4a17fa613c2bc151e5c2b0df4f4dd48f9 的 scripts/blender、scripts/automation、scripts/modules。其 blender 和 SVG 为指向原目录的目录联接，勿跟随清理。

## 验收及回退

- [生产同步及隔离导出回执](../output/fit-release/v2-verified.json) 记录新增 Y3 后第二次零增量。正式队列 0。隔离库从 2022 Maybach 旧工程导出一次，六个原始视角加合成图全部比对。查看 [301 原稿](../output/fit-release/test301/d2cffb66b70d5fe2c7da4bd045341708-1/301.svg)。
- python -X utf8 cloud/check.py 使用临时数据库、真实 F1 服务代码与模拟身份，验证新增车和版型、权限、重复同步、审核入库、重复审核和桌面及手机界面。依赖本机 atlas-test 与相邻 all_cars_data 工作树。ECS v2/stage_check.py 使用同机 F1 代码、真实单年资料、临时图库和模拟审核身份，不接触正式图库写入。案例完整、单年 ID 为 0df9c7acfc06587ee69324577f5b5f89-2022，实车未验证。
- ECS 服务 fit-cloud 仅监听 127.0.0.1:8857。版本二基线包由 cloud/package_v2.py 生成，依赖 atlas-test。发布前核对 SHA，隔离验收后只安装 service.py、index.html、delta.py、exports.py、gallery.py、handoff.py。旧 install.sh、publish.sh、navigation.py 和 accept.py 是首版专用，不用于更新。
- 回退时保留 /var/lib/fit-cloud/paused。等待回传结束，停本机 relay.py，备份 queue.db。核对 /opt/fit-cloud/v2-installed.sha256，从 before-v2 恢复 service.py、handoff.py 和 index.html 后重启 fit-cloud。正式数据库保留。首版不展示增量和 301 记录，不要用旧数据库覆盖新增数据。已写入的正式案例通过 F1 自身的版本与回收流程维护。
