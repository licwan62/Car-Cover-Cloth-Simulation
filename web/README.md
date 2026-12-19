# 画板导出工作台

## 导入与选择

- 在文件目录里搜索名称或路径，或点击单个文件。列标题、按序号和「只选首个画板」作用于当前范围的所有页，未匹配的文件保留原有选择。序号从 1 开始，支持「1, 3-5」这样的组合。
- 同一行内拖动缩略图或右上角的手柄可改变顺序。聚焦手柄后可以使用方向键、Home 和 End。点击文件名可在详情中指定跨页目标位置、修改分片后缀或恢复原顺序。
- 选中状态和自定义后缀跟随原画板。默认分片名、列选择和整体 PDF 页序使用调整后的位置。操作只影响本次工作台会话。
- 顶部「一键导出」下载所有已选画板，包含当前搜索结果之外的已选项。没有勾选时，顶部「导出全部」处理当前范围的全部有效画板。行内和详情里的导出按钮只处理该文件，优先导出勾选项。支持文件选择器的浏览器还可用「另存为」。
- 浏览器用 PDF.js 分块读取 AI 中的 PDF 兼容内容或普通 PDF。正常预览无需上传文件。手动选择服务器预览或导出时才提交原文件。每份文件最多 200 个画板，单次请求最多 30 个文件且含表单的总大小不超过 60 MiB。超出单批限制时浏览器分批提交，通过 zip.js 合并下载。重名输出需要修改后缀或分次导出。

## 本地运行

从仓库根目录执行。依赖准备脚本从 npm 下载固定版本，核对 SHA-512 后仅提取所需浏览器资源及许可文件到 web/assets/vendor/。该目录是构建产物，发布时需要随静态资源一起复制。

~~~powershell
python -m pip install -r web/requirements.txt
python web/deploy/prepare_assets.py
python -m flask --app web.app run --host 127.0.0.1 --port 8785
~~~

本地预览地址为 http://127.0.0.1:8785/ 。线上由 ECS 的 Nginx 为 /ai-artboards/ 注入统一导航和主题，并提供访问认证。前端模块和 API 都使用相对路径。PLT 转换还需系统提供 pdftops、pstoedit 和 Ghostscript。

## 回归测试

~~~powershell
python -m pip install playwright
python -m playwright install chromium
python -m unittest discover -s tests/web -v
~~~

测试使用临时回环端口、真实 Flask 导出接口和内存生成的 PDF。覆盖跨页选择、移动端、拖动排序、原始画板与后缀关联、文件详情焦点、下载和多批 ZIP 校验。导出接口通过 orders 显式传入每个文件的原始页码序列，未传入时沿用升序，兼容旧版页面。
