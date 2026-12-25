from relay import ROOT, OUT, payload, sha
import zipfile, json

with zipfile.ZipFile(OUT / "fit2.zip", "w", 8) as z:
    for n in [
        "service.py", "cloud_store.py",
        "handoff.py",
        "delta.py",
        "gallery.py",
        "exports.py",
        "index.html",
        "stage_check.py",
    ]:
        z.write(ROOT / "cloud" / n, n)
    for a, b in payload(OUT / "atlas-test").items():
        z.writestr("verify/" + a + ".png", b)
    z.writestr(
        "verify/info.json",
        json.dumps(
            dict(
                atlas=sha((OUT / "atlas-test/301.svg").read_bytes()),
                script=sha(
                    (ROOT / "scripts/blender/301_export_six_views.py").read_bytes()
                ),
            )
        ),
    )
print(sha((OUT / "fit2.zip").read_bytes()))
