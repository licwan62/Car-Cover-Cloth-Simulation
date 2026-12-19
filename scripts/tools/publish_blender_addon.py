"""Publish only Blender light packages to an isolated branch. Never stage the working tree."""

import ast
import hashlib
import json
import os
import subprocess
import sys
from zipfile import ZipFile

from build_blender_addon import OUT, ROOT, build

BRANCH = "codex/blender-addon"
REMOTE = "https://github.com/licwan62/Car-Cover-Cloth-Simulation.git"
RAW = "https://raw.githubusercontent.com/licwan62/Car-Cover-Cloth-Simulation/refs/heads/codex/blender-addon/"
TOOLS = ROOT / "scripts/tools"


def git(*args, data=None):
    cmd = ["git"]
    if os.getenv("HTTPS_PROXY"):
        cmd += ["-c", "http.proxy=" + os.environ["HTTPS_PROXY"]]
    return subprocess.check_output([*cmd, *args], cwd=ROOT, input=data).decode().strip()


def release():
    ref = "refs/heads/" + BRANCH
    remote = git(
        "ls-remote",
        "--exit-code" if "--existing" in sys.argv else "--refs",
        REMOTE,
        ref,
    )
    parent = []
    entry = TOOLS / "portable_blender_addon.py"
    source = entry.read_text(encoding="utf-8")
    version = ast.literal_eval(ast.parse(source).body[1].value)["version"]
    if remote:
        commit = remote.split()[0]
        git("fetch", "--no-tags", REMOTE, ref)
        parent = ["-p", commit]
        old = tuple(json.loads(git("show", commit + ":latest.json"))["version"])
        if old >= version:
            new = (*old[:2], old[2] + 1)
            source = source.replace(f'"version": {version}', f'"version": {new}', 1)
            if ast.literal_eval(ast.parse(source).body[1].value)["version"] != new:
                raise ValueError("Check bl_info version")
            entry.write_text(source, encoding="utf-8")
            version = new
    build(False)
    archive = OUT / "CarCover-Tools.zip"
    sha = hashlib.sha256(archive.read_bytes()).hexdigest()
    tag = ".".join(map(str, version))
    meta = json.dumps({"version": version, "sha256": sha}, indent=2).encode()
    win = OUT / "CarCover-Windows.zip"
    with ZipFile(win, "w") as z:
        z.write(archive, archive.name)
        z.write(TOOLS / "install_blender_addon.py", "install.py")
        z.writestr(
            "Install.cmd",
            (TOOLS / "install_blender_addon.cmd")
            .read_bytes()
            .replace(b"CHECKSUM", sha.encode()),
        )
    readme = f"""# Blender 车衣工具  v{tag}

[Windows 安装包]({RAW}{win.name}) · [轻量版插件 ZIP]({RAW}{archive.name})

Windows 默认安装的 Blender 5.2 请先保存工作并退出，解压 Windows 安装包，双击 Install.cmd。首次安装会启用插件并保存 Blender 偏好设置。

其他安装路径可在 Blender 5.2 的「偏好设置 → 插件 → 从磁盘安装」直接选择 CarCover-Tools.zip 并启用。请勿与项目启动脚本或完整版重复安装。旧版用户请先备份自建文件并记录外部库路径。

车衣工具、性能优化位于 3D 视图顶部。按 N 打开车辆模型库。轻量版不含模型，在插件偏好设置选择包含 library.json 的 vehicle-library 目录。

允许 Blender 在线访问后，点「车衣工具 → 检查并更新」。更新成功后保存工作并重启。仅手动检查，下载来源为本分支。

插件 SHA-256 为 {sha}。
"""
    files = {
        archive.name: archive.read_bytes(),
        win.name: win.read_bytes(),
        "latest.json": meta,
        "README.md": readme.encode(),
    }
    lines = []
    for name, content in files.items():
        blob = git("hash-object", "-w", "--stdin", data=content)
        lines.append(f"100644 blob {blob}\t{name}\n")
    tree = git("mktree", data="".join(lines).encode())
    rev = git("commit-tree", tree, *parent, "-m", "Blender Car Cover Tools v" + tag)
    if "--prepare" not in sys.argv:
        git("push", REMOTE, rev + ":" + ref)
    print(tag, rev, sha)


if __name__ == "__main__":
    release()
