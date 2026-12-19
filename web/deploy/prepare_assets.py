"""Build the self-hosted browser dependencies. Run once before publishing web/assets."""
import base64
import hashlib
import io
from pathlib import Path
import tarfile
from urllib.request import urlopen


VENDOR = Path(__file__).resolve().parents[1] / "assets" / "vendor"


def install(package, integrity, dest, includes):
    with urlopen(f"https://registry.npmjs.org/{package}.tgz", timeout=60) as response:
        data = response.read()
    if hashlib.sha512(data).digest() != base64.b64decode(integrity):
        raise ValueError(f"Integrity check failed for {package}")
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        for item in tar:
            name = item.name.removeprefix("package/")
            if not item.isfile() or not name.startswith(includes):
                continue
            target = (VENDOR / dest / name).resolve()
            target.relative_to(VENDOR / dest)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(tar.extractfile(item).read())


if __name__ == "__main__":
    install("pdfjs-dist/-/pdfjs-dist-6.5.438",
            "vg8Pw1x+AFKy4AMDvhuWl5cOYV8d698UoEANoFFhc79hqXDnZQqnOXoxw3HG907WHOg1JYOvLhP756boddFxpA==",
            "pdfjs", ("LICENSE", "build/pdf.min.mjs", "build/pdf.worker.min.mjs",
                      "standard_fonts/", "cmaps/", "iccs/", "wasm/"))
    install("@zip.js/zip.js/-/zip.js-2.27.0",
            "l+MBRJNN6a4wt2sVc/8Hl9kh/RqI2N9XZ1YxjB9o9OoJR8dTQpLITZrxYWfBe3cTYAIPhhe7rGLtcv/0A02LPg==",
            "zip", ("LICENSE", "dist/zip-core-external.min.js"))
