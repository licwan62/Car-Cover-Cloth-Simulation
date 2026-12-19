"""Background download adapter for the installed Sketchfab Blender plugin 1.8.
Reuses the official plugin's login and v3 request builder. Never writes credentials,
signed URLs or request headers to the workbench. Runs in a fresh Blender process.
"""

import hashlib
import json
import re
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

import addon_utils
import requests

LIMIT = 1024**3


def fetch(uid, path):
    if not re.fullmatch("[0-9a-f]{32}", uid):
        raise ValueError("Sketchfab UID 无效")
    sf = addon_utils.enable(
        "sketchfab-plugin-1-8-0", default_set=False, persistent=False
    )
    if not sf:
        raise RuntimeError("请在 Blender 安装 Sketchfab 插件 1.8.0")
    # Same cached sign-in path as activate_plugin, without launching the search UI.
    sf.get_sketchfab_login_props().api_token = sf.Cache.get_key("api_token") or ""
    api = sf.get_sketchfab_props().skfb_api
    api.build_headers()
    if not api.is_user_logged():
        raise RuntimeError("请先登录 Blender 的 Sketchfab 插件")

    def get(url):
        if urlsplit(url).hostname != "api.sketchfab.com" or not url.startswith(
            "https://"
        ):
            raise ValueError("下载地址无效")
        response = requests.get(
            url, headers=api.headers, timeout=(10, 45), allow_redirects=False
        )
        if response.status_code != 200:
            raise RuntimeError(
                f"Sketchfab 返回 {response.status_code}，请检查插件登录和模型下载权限"
            )
        return response.json()

    model = get(sf.Config.SKETCHFAB_MODEL + "/" + uid)
    if model["uid"] != uid or not model.get("isDownloadable"):
        raise ValueError("模型不允许下载")
    sources = get(sf.Utils.build_download_url(uid))
    fmt = next((f for f in ["glb", "gltf"] if f in sources), None)
    if not fmt:
        raise ValueError("模型没有 GLB 或 glTF 下载")
    signed = sources[fmt]
    target = urlsplit(signed["url"])
    if target.scheme != "https" or not (target.hostname or "").endswith(
        (".sketchfab.com", ".amazonaws.com", ".sketchfabcdn.com")
    ):
        raise ValueError("平台未返回已支持的存储域名")
    size = int(signed.get("size") or 0)
    if size > LIMIT:
        raise ValueError("下载包超过 1 GiB")
    path.mkdir(parents=True, exist_ok=True)
    dest = path / ("original.glb" if fmt == "glb" else "original.zip")
    if dest.exists():
        raise FileExistsError("已经保留同名来源包")
    digest = hashlib.sha256()
    with tempfile.TemporaryDirectory(dir=path) as tmp:
        partial = Path(tmp) / "archive"
        with (
            requests.get(
                signed["url"], stream=True, timeout=(15, 100), allow_redirects=False
            ) as r,
            partial.open("xb") as f,
        ):
            if r.status_code != 200:
                raise ValueError(f"模型下载失败 HTTP {r.status_code}")
            for chunk in r.iter_content(1024 * 256):
                if f.tell() + len(chunk) > LIMIT:
                    raise ValueError("下载包过大")
                digest.update(chunk)
                f.write(chunk)
        if size and partial.stat().st_size != size:
            raise ValueError("下载不完整")
        with partial.open("rb") as f:
            if f.read(4) not in (b"glTF", b"PK\x03\x04"):
                raise ValueError("下载格式不符")
        partial.rename(dest)
    license = model.get("license") or {}
    info = {
        "uid": uid,
        "title": model["name"],
        "url": model["viewerUrl"],
        "author": model["user"]["username"],
        "author_url": model["user"]["profileUrl"],
        "license": license.get("label", ""),
        "license_url": license.get("url", ""),
        "format": fmt,
        "file": dest.name,
        "bytes": dest.stat().st_size,
        "sha256": digest.hexdigest(),
    }
    (path / "source.json").write_text(
        json.dumps(info, ensure_ascii=False, indent=2), encoding="utf8"
    )
    print("Downloaded", uid, fmt, info["bytes"])


if __name__ == "__main__":
    a, b = sys.argv[sys.argv.index("--") + 1 :]
    try:
        fetch(a, Path(b))
    except requests.RequestException as exc:
        raise RuntimeError("Sketchfab 网络请求失败 " + type(exc).__name__) from None
