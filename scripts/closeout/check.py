"""Exercise F1 transaction, duplicate detection and PDF preview in a private database."""

import json
import os
import sys
import tempfile
from pathlib import Path

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run

cars = run.ROOT.parent / "all_cars_data"
sys.path.insert(0, str(next((cars / "nodes").glob("F1.*/src/service"))))
folder = Path(sys.argv[1]).resolve()


def local_export(directory, p):
    with pymupdf.open(p["ai"]) as ai, pymupdf.open() as doc:
        doc.insert_pdf(
            ai,
            from_page=p["page"] - 1,
            to_page=p["page"] - 1,
            links=False,
            annots=False,
        )
        doc.xref_set_key(doc[0].xref, "PieceInfo", "null")
        raw = doc.tobytes(garbage=4, deflate=True)
        (folder / (p["size"] + "-preview.pdf")).write_bytes(raw)
        return raw


with tempfile.TemporaryDirectory(dir=folder, ignore_cleanup_errors=True) as tmp:
    directory = Path(tmp)
    (directory / "patterns.json").write_text("[]")
    os.environ.update(
        FIT_DATA=tmp,
        FIT_PATTERNS=str(directory / "patterns.json"),
        PRODUCT_CENTER=str(cars / "work/f1/base"),
        CAR_DATA=str(cars / "work/f1/hail17/new/car/data/generated"),
    )
    import receive

    plan = json.loads((folder / "delivery.json").read_bytes())
    patterns = plan["patterns"]
    packages = plan["packages"]
    if len(sys.argv) > 2:
        packages = packages[: int(sys.argv[2])]
    for pkg in packages:
        path = folder / pkg["file"]
        assert run.sha(path) == pkg["sha"]
        os.link(path, directory / path.name)
    run.write(directory / "delivery.json", {"patterns": patterns, "packages": packages})
    result = receive.run(directory, local_export)
    print(len(result["drawings"]), len(result["fits"]), result["errors"], flush=True)
    assert not result["errors"] and packages
    assert receive.run(directory, local_export) == result
    with receive.s.connect() as db:
        for kind, count in [
            ("drawing", len(patterns)),
            ("fit", len(packages)),
            ("job", len(packages)),
        ]:
            assert len(receive.s.all_docs(db, kind)) == count
    print("repeat OK")
