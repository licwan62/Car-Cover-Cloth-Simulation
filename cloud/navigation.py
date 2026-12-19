"""Apply only to the reviewed shared navigation baseline."""

from pathlib import Path
from hashlib import sha256
import shutil

base = Path(__file__).resolve().parents[1]
nav = base.parent / "all_cars_data/scripts/ecs-navigation"
out = base / "output/fit-release/base"
js = nav / "ecs-quick-nav.js"
home = nav / "changes/site-navigation.html"
old = "ee90f934d92e"
assert sha256(js.read_bytes()).hexdigest().startswith(old)
for p in (js, home):
    shutil.copy(p, out / p.name)
s = (
    js.read_bytes()
    .decode()
    .replace(
        "    ['设计与交付', [",
        "    ['设计与交付', [\n      ['sew','自动套车','/fit-cloud/','审核模型、选择版型与对比模拟结果'],",
    )
    .replace(
        '    sewing:["车缝工作台",2],',
        '    sewing:["车缝工作台",2],\n    "fit-cloud":["自动套车",2,"#q","搜索模型或版型"],',
    )
)
assert s.count("fit-cloud") == 2
js.write_bytes(s.encode())
new = sha256(js.read_bytes()).hexdigest()[:12]
home.write_bytes(home.read_bytes().replace(old.encode(), new.encode()))
print(new)
