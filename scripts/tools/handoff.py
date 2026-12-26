"""Windows shift checks for the Car Cover Qsync pairs. Python 3.11+."""
import argparse
import json
import os
import re
import shlex
import socket
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from compare_qsync import ROOT, inventory, digest, read

NAS = "/share/Projects/Car Cover Cloth Simulation"
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
       "-o", "ServerAliveInterval=20", "-o", "ServerAliveCountMax=3", "qnap-nas"]
FIND = ('find illustrator blender -type f ! -path "*/.qsyncclient/*" '
        '! -path "*/@Recently-Snapshot/*" ! -path "*/.@__thumb/*" -print0')
SKIP = {"desktop.ini", "thumbs.db", ".ds_store"}


def remote(command, data=b"", timeout=40):
    script = "set -eo pipefail\ncd " + shlex.quote(NAS) + "\n" + command
    proc = subprocess.run(SSH + ["bash -c " + shlex.quote(script)], input=data,
                          capture_output=True, timeout=timeout)
    if proc.returncode:
        raise RuntimeError(proc.stderr.decode(errors="replace")[-600:] or "NAS 命令失败")
    return proc.stdout


def remote_stats():
    result = {}
    for row in remote(FIND + ' | xargs -0 stat -c "%s %Y %n"', timeout=180).decode().splitlines():
        size, stamp, name = row.split(" ", 2)
        if Path(name).name.lower() not in SKIP:
            result[name] = (int(size), int(stamp))
    return result


def nas_scan(folder):
    before = remote_stats()
    target = folder / "nas.sha256"
    target.write_bytes(remote(FIND + " | xargs -0 sha256sum", timeout=3600))
    hashes = read(target)
    if before != remote_stats() or before.keys() != hashes.keys():
        raise RuntimeError("NAS 文件在核对期间变化，请等待同步后重试")
    return {name: [before[name][0], sha] for name, sha in hashes.items()}


def local_stats():
    out = {}
    for name, path in inventory():
        st = path.stat()
        out[name] = (path, st.st_size, st.st_mtime_ns)
    return out


def local_scan(folder, before):
    target = folder / "local.sha256"
    with target.open("x", encoding="utf-8", newline="\n") as stream:
        for name, (path, _, _) in before.items():
            print(digest(path), name, sep="  ", file=stream)
    return {name: [before[name][1], sha] for name, sha in read(target).items()}


def scan(folder):
    before = local_stats()
    with ThreadPoolExecutor(2) as pool:
        nas = pool.submit(nas_scan, folder)
        local = local_scan(folder, before)
        peer = nas.result()
    if before != local_stats():
        raise RuntimeError("本机文件在核对期间变化，请等待同步后重试")
    return local, peer


def git_info():
    def git(*args):
        p = subprocess.run(["git", "-c", "core.quotepath=false", *args], cwd=ROOT,
                           env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"},
                           capture_output=True, timeout=60)
        if p.returncode:
            raise RuntimeError("Git 检查失败 " + p.stderr.decode(errors="replace")[:240])
        return p.stdout.decode().rstrip("\n")
    head = git("rev-parse", "HEAD")
    branch = git("branch", "--show-current")
    changes = git("status", "--porcelain=v1", "-uall").splitlines()
    paired = [x for x in changes if x.startswith(('?? illustrator/', '?? "illustrator/'))]
    changes = [x for x in changes if not x.startswith(('?? illustrator/', '?? "illustrator/'))]
    upstream = git("ls-remote", "--exit-code", "origin", "refs/heads/main").split()[0]
    return head, branch, upstream, changes, len(paired)


def editor_info():
    command = """
    $ErrorActionPreference='Stop'
    [Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
    $apps=@(Get-Process | Where-Object { $_.ProcessName -in 'Illustrator','blender','Qsync' } |
        Select-Object ProcessName,MainWindowTitle)
    ConvertTo-Json -InputObject $apps -Compress
    """
    rows = json.loads(subprocess.check_output(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command], timeout=25))
    running = any(r["ProcessName"].lower() == "qsync" for r in rows)
    editors = [r["ProcessName"] + " " + r["MainWindowTitle"] for r in rows
               if r["ProcessName"].lower() != "qsync"]
    return running, editors


def previous():
    raw = remote('export LC_ALL=C; latest=""; '
                 'for file in handoff/shift-*.json; do latest="$file"; done; '
                 'if [ -f "$latest" ]; then cat "$latest"; fi')
    if not raw:
        return None
    data = json.loads(raw)
    if data.get("schema") != 1 or not data.get("files"):
        raise ValueError("上次交接清单格式无效")
    return data


def save_receipt(data):
    payload = json.dumps(data, ensure_ascii=False, sort_keys=True).encode()
    command = """
    mkdir -p handoff
    temp=$(mktemp handoff/.pending.XXXXXXXX)
    trap 'rm -f "$temp"' EXIT
    cat > "$temp"
    dest="handoff/shift-$(date -u +%Y%m%dT%H%M%SZ).json"
    ln "$temp" "$dest"
    cat "$dest"
    """
    if remote(command, payload) != payload:
        raise RuntimeError("NAS 回读交接清单不一致")


def differences(local, peer, label):
    rows = []
    counts = []
    for category, names in [
        ("仅本机", local.keys() - peer.keys()),
        ("仅" + label, peer.keys() - local.keys()),
        ("大小或摘要不同", {n for n in local.keys() & peer.keys() if local[n] != peer[n]}),
    ]:
        counts.append(f"{category} {len(names)}")
        rows.extend(f"{category}  {name}" for name in sorted(names))
    return f"对照{label}，一致 {len(local.keys() | peer.keys()) - len(rows)}，" + "，".join(counts), rows


def run(mode, folder, summary, details):
    start = mode == "start"
    issues = []
    running, editors = editor_info()
    summary.append("Qsync 进程" + ("正在运行" if running else "未检测到"))
    if not running:
        issues.append("请检查 Qsync 登录、配对和同步队列")
    if editors:
        summary.append("编辑器已打开，只能检查已保存文件，请确认已保存")
        details.extend(editors)
        if any("*" in title for title in editors):
            issues.append("窗口标题带星号，可能有未保存的修改")
    if not (ROOT / "AI").is_dir():
        issues.append("项目 AI 入口缺失，请核对 illustrator 配对和目录联接")
    old = previous()
    if old:
        summary.append(f"上次收工 {old['time']}  {old['host']}  Git {old['head'][:12]}")
    else:
        summary.append("尚无收工记录，本次只能核对 NAS 和 Git")
        if start:
            issues.append("无法验证上一台电脑的收工版本")
    print("正在并行核对本机和 NAS 文件大小及 SHA-256，请保持文件不变，可能需要几分钟。", flush=True)
    local, nas = scan(folder)
    summary.append(f"本机 {len(local)} 个文件，共 {sum(v[0] for v in local.values()):,} 字节")
    line, rows = differences(local, nas, "NAS")
    summary.append(line)
    if rows:
        issues.append("两端有差异，请检查明细和 Qsync 状态")
        details.extend(["[本机与 NAS]", *rows])
    conflicts = sorted(n for n in local.keys() | nas.keys()
                       if re.search(r"conflict|冲突|衝突", Path(n).name, re.I))
    if conflicts:
        issues.append(f"发现 {len(conflicts)} 个疑似冲突副本")
        details.extend(["[疑似冲突]", *conflicts])
    head, branch, upstream, changes, paired = git_info()
    summary.append(f"Git {branch} {head[:12]}，远端 main {upstream[:12]}，工作区变更 {len(changes)} 项")
    if paired:
        summary.append(f"另有 {paired} 项 illustrator 未跟踪文件，已按 Qsync 文件核对")
    if branch != "main" or head != upstream:
        issues.append("Git 分支或提交与远端 main 不一致")
    if changes:
        issues.append("存在 Git 未提交的代码、图纸或其他文件")
        details.extend(["[Git 工作区]", *changes])
    if old:
        line, delta = differences(local, old["files"], "上次收工")
        summary.append(line)
        if delta:
            details.extend(["[与上次收工比较]", *delta])
        if start:
            if delta or old["head"] != head:
                issues.append("与上次收工记录不同，请核对变更")
            if not old["ok"]:
                issues.append("上次收工仍有待核对项，不能确认已完整接收")
        elif old["files"].keys() - local.keys():
            issues.append("上次收工的部分文件本次已不存在，请确认是否有意移除")
    summary.extend("待核对  " + item for item in issues)
    if not start:
        record = dict(schema=1, host=socket.gethostname(), time=datetime.now().astimezone().isoformat(),
                      head=head, files=local, ok=not issues, issues=issues)
        save_receipt(record)
        summary.append("已写入并回读 NAS 收工记录" + ("（含待核对项）" if issues else ""))
    return int(bool(issues))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["start", "finish"])
    mode = parser.parse_args().mode
    folder = ROOT / "output" / "handoff" / (datetime.now().strftime("%Y%m%d-%H%M%S-%f-") + mode)
    folder.mkdir(parents=True)
    summary = ["开工检查" if mode == "start" else "收工同步检查", str(folder)]
    details = []
    print(*summary, sep="\n", flush=True)
    try:
        code = run(mode, folder, summary, details)
    except Exception as exc:
        code = 2
        summary.append("检查未完成，请检查网络、SSH 别名 qnap-nas、Git 及文件访问权限。")
        summary.append(str(exc)[:900])
    summary.append(["核对通过", "存在待核对项", "检查失败"][code])
    report = folder / "report.txt"
    report.write_text("\n".join([*summary, "", *details]) + "\n", encoding="utf-8-sig")
    print(*summary[2:], sep="\n")
    print("完整报告", report)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
