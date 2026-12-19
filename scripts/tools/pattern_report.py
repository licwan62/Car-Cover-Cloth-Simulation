"""Build an offline, searchable review queue from audit_patterns.py results."""
from pathlib import Path
from collections import Counter, defaultdict
from html import escape
from hashlib import sha256
import json
import re
import xml.etree.ElementTree as ET
from audit_patterns import CACHE, RESULT, ROOT, SAMPLES, svg


def drawing(root):
    raw=[]
    read=svg.drawing_contour_reader(root)
    for el in root.iter():
        if el.tag.split("}")[-1] not in svg.OUTLINES:continue
        try: raw.extend(read(el))
        except ValueError:continue
    if not raw:return None
    xs,ys=zip(*(p for a,b,c in raw for p in (a,b,*(c or ()))))
    view=[min(xs),min(ys),max(xs)-min(xs),max(ys)-min(ys)]
    parts=[svg.path_data([s]) for s in raw]
    return [view," ".join(parts)]


def build():
    doc=json.loads((CACHE/"scan.json").read_text(encoding="utf8"))
    rows=doc["records"]
    active=Counter()
    thumbs={}
    def show(path):
        if path.name in thumbs:return path.name
        if not path.is_file():return
        r=ET.parse(path).getroot()
        layer=r.find(".//*[@id='PANEL']")
        thumbs[path.name]=drawing(r if layer is None else layer)
        return path.name
    review={"需要配对","试缝待确认","已生成待核对","校验失败","选择画板","无法识别","未提取"}
    for r in rows:
        p=ROOT/r["path"]
        r["archive"]=bool({".bak","归档"}.intersection(p.parts))
        r["source"]=p.as_uri()
        r["digest"]=sha256(p.read_bytes()).hexdigest()
        r["review"]=r["status"] in review
        if not r["archive"]: active[r["status"]]+=1
        if "sample" in r:
            sample=SAMPLES/r["sample"]
            r["thumb"]=show(sample)
            html=sample.with_name(sample.stem+"_缝合报告.html")
            if html.exists():r["report"]=html.as_uri()
        elif p.suffix.lower()==".svg":
            root=svg.without_dimensions(ET.parse(p).getroot())
            r["thumb"]=r["digest"]
            thumbs[r["digest"]]=drawing(root)
    for b in doc["boards"]:
        b["key"]=b["svg"].split("-")[0]
        b["thumb"]=show(CACHE/"boards"/b["svg"])
    rows.sort(key=lambda r:(not r["review"],r["archive"],r["status"]=="选择画板",r["path"]))
    RESULT.mkdir(parents=True,exist_ok=True)
    (RESULT/"核对结果.json").write_text(json.dumps(doc,ensure_ascii=False,indent=2),encoding="utf8")
    tpl=Path(__file__).with_name("pattern_audit.html").read_text("utf8")
    payload=json.dumps(dict(**doc,thumbs=thumbs),ensure_ascii=False).replace("<","\\u003c")
    (RESULT/"缝合核对.html").write_text(tpl.replace("__DATA__",payload),encoding="utf8")
    print(len(rows),active,len(thumbs),sum(1 for r in rows if r["review"]))

if __name__=="__main__":build()
