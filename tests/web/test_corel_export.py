"""CorelDRAW PDF import regression."""
import io
import unittest
import zipfile

import pymupdf
from pypdf import PdfReader
from web.app import app


class CorelExport(unittest.TestCase):
    def test_large_canvas(self):
        with pymupdf.open() as doc:
            for scale in (10, 1):
                p = doc.new_page(width=2834, height=600)
                p.insert_text((30, 40), f"Scale {scale}")
                p.draw_rect((20, 20, 180, 80))
                doc.xref_set_key(p.xref, "UserUnit", str(scale))
                doc.xref_set_key(p.xref, "PieceInfo", "null" if scale == 1 else "<< /AI << /Private (test) >> >>")
            data = doc.tobytes()
        r = app.test_client().post("/export", data={
            "files": (io.BytesIO(data), "sample.ai"), "format": "PDF", "mode": "both",
            "jobs": '[{"1":"large","2":"normal"}]', "orders": "[[2,1]]"})
        self.assertEqual(r.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(r.data)) as z:
            for name, scales in [("sample", [1, 10]), ("sample-large", [10]), ("sample-normal", [1])]:
                raw = z.read(name + ".pdf")
                pages = PdfReader(io.BytesIO(raw)).pages
                self.assertEqual(len(pages), len(scales))
                with pymupdf.open(stream=raw, filetype="pdf") as pdf:
                    for page, q, scale in zip(pages, pdf, scales):
                        self.assertNotIn("/PieceInfo", page)
                        self.assertEqual(page.user_unit, 1)
                        self.assertEqual(page.mediabox.width, 2834 * scale)
                        self.assertEqual(page.mediabox.height, 600 * scale)
                        self.assertEqual(q.get_text().strip(), f"Scale {scale}")
                        self.assertEqual(q.get_drawings()[0]["rect"].width, 160 * scale)
