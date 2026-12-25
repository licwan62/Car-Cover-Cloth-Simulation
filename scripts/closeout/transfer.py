"""Send a checksummed archive to the existing ECS services via Workbench."""

import hashlib
import json
import re
import shlex
import subprocess
import zipfile
from pathlib import Path

TARGET = ["--region", "cn-hangzhou", "--instance-id", "i-bp1i9j887jm3w0clzttz"]
SERVICE = "/opt/cover-fits/current"


def remote(command):
    result = json.loads(
        subprocess.check_output(
            [
                "workbench",
                "exec",
                *TARGET,
                "--timeout",
                "900",
                "-o",
                "json",
                "-c",
                command,
            ]
        )
    )
    if result["exit_code"]:
        raise RuntimeError(result["stderr"])
    return result["stdout"].strip()


def build(folder):
    plan = json.loads((folder / "delivery.json").read_bytes())
    archive = folder / "closeout.zip"
    with zipfile.ZipFile(archive, "w") as out:
        out.write(Path(__file__).with_name("receive.py"), "receive.py")
        # Send only file names to the service.
        for p in plan["patterns"]:
            path = Path(p["ai"])
            out.write(path, path.name)
            p["ai"] = path.name
            p["sewing"] = Path(p["sewing"]).name
        for pkg in plan["packages"]:
            out.write(folder / pkg["file"], pkg["file"])
        out.writestr("delivery.json", json.dumps(plan, ensure_ascii=False))
    return archive


def deliver(folder):
    archive = build(folder)
    with archive.open("rb") as src:
        key = hashlib.file_digest(src, "sha256").hexdigest()
    tmp = remote("mktemp -d /tmp/cover-r2.XXXXXXXXXX")
    if not re.fullmatch(r"/tmp/cover-r2\.[a-zA-Z0-9]{10}", tmp):
        raise ValueError(tmp)
    try:
        subprocess.run(
            ["workbench", "upload", str(archive), tmp + "/", *TARGET], check=True
        )
        script = f"""set -eu
cd {tmp}
echo '{key}  closeout.zip' | sha256sum -c -
chgrp cover-fits . closeout.zip
chmod 750 .
chmod 640 closeout.zip
cd {SERVICE}
runuser -u cover-fits -- env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH={SERVICE} {SERVICE}/env/bin/python -c {shlex.quote(BOOT)} {tmp}/closeout.zip"""
        output = remote(script)
        receipt = json.loads(output.split("RECEIPT=")[-1])
        (folder / "receipt.json").write_text(
            json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf8"
        )
        print(
            "ECS",
            len(receipt["drawings"]),
            "份版型",
            len(receipt["fits"]),
            "组效果图",
            receipt["errors"],
        )
        if receipt["errors"]:
            raise RuntimeError("部分入库失败，见 receipt.json")
    finally:
        remote(
            f"if test -f {tmp}/closeout.zip; then unlink {tmp}/closeout.zip; fi; rmdir {tmp}"
        )


BOOT = """
import sys, tempfile, zipfile, runpy
from pathlib import Path
with tempfile.TemporaryDirectory(prefix="cover-r2-") as tmp:
    with zipfile.ZipFile(sys.argv[1]) as archive:
        archive.extractall(tmp)
    sys.argv=[str(Path(tmp)/"receive.py"),tmp]
    runpy.run_path(sys.argv[0],run_name="__main__")
"""
