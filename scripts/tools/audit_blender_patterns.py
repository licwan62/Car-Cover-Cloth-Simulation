"""Run with blender --background --factory-startup --python … after audit_patterns."""

from collections import defaultdict, Counter
import json
from pathlib import Path
import runpy
import xml.etree.ElementTree as ET
import hashlib

root = Path(__file__).resolve().parents[2]
cache = root / "output/automation/pattern-audit"
sew = runpy.run_path(str(root / "scripts/blender/002_sew_from_svg.py"))
cloth = runpy.run_path(str(root / "scripts/blender/004_reconstructed_cloth.py"))
out = cache / "blender.json"
results = {}
checked = {}
for path in (cache / "samples").glob("*.svg"):
    key = hashlib.sha256(path.read_bytes()).hexdigest()
    if key in checked:
        results[path.name] = checked[key]
        continue
    try:
        doc = ET.parse(path).getroot()
        panels, seams, hems, pairs = sew["_semantic_svg"](str(path), root=doc)
        if not hems:
            raise ValueError("无下摆")
        if doc.get("data-stitch-layout") == "reconstructed-mm":
            owner = {
                e.get("id"): e.get("data-panel") for e in doc.find(".//*[@id='HEM']")
            }
            groups = defaultdict(list)
            for a, b in pairs:
                if len(seams[a]) != len(seams[b]):
                    raise ValueError("缝点数量不一致")
            for name, line in {**seams, **hems}.items():
                k = owner[name] if name in hems else name.split("_")[1]
                groups[k].append([(round(pt.x, 2), round(pt.y, 2)) for pt in line])
            if set(panels) != {"PANEL_" + k for k in groups}:
                raise ValueError("裁片边界缺失")
            for strokes in groups.values():
                ring = cloth["_ring"](strokes)
                verts, faces, _ = cloth["_triangulate"](ring)
                if not faces:
                    raise ValueError("空网格")
            status = "闭合与网格通过"
        else:
            status = "SVG 语义读取通过"
    except Exception as exc:
        status = "失败 " + str(exc)[:100]
    results[path.name] = checked[key] = status
out.write_text(json.dumps(results, ensure_ascii=False), encoding="utf8")
print(Counter(results.values()).most_common(10))
