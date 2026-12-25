"""Browser integration checks. Prepare web assets and install Playwright Chromium first."""
import io
import json
import threading
import unittest
import zipfile

import pymupdf
from playwright.sync_api import expect, sync_playwright
from werkzeug.middleware.dispatcher import DispatcherMiddleware
from werkzeug.serving import WSGIRequestHandler, make_server
from werkzeug.wrappers import Response

from web.app import app


def sample(name, count):
    with pymupdf.open() as pdf:
        for i in range(count):
            page = pdf.new_page(width=288, height=144)
            page.insert_text((20, 35), f"{name} page {i + 1}")
        return {"name": name + ".pdf", "mimeType": "application/pdf", "buffer": pdf.tobytes()}


class Quiet(WSGIRequestHandler):
    def log_request(self, *args, **kwargs):
        pass


class TestArtboards(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch()
        dispatch = DispatcherMiddleware(Response(""), {"/ai-artboards": app})
        cls.server = make_server("127.0.0.1", 0, dispatch, threaded=True, request_handler=Quiet)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.browser.close()
        cls.pw.stop()

    def setUp(self):
        page = self.page = self.browser.new_page(locale="zh-CN")
        self.posts, self.errors = [], []
        page.on("pageerror", lambda err: self.errors.append(str(err)))
        page.on("request", lambda req: self.posts.append(req.url.split("/")[-1]) if req.method == "POST" else None)
        page.add_init_script("window.showSaveFilePicker=undefined")
        page.goto(f"http://127.0.0.1:{self.server.server_port}/ai-artboards/")

    def tearDown(self):
        self.page.close()
        self.assertFalse(self.errors)

    def load(self, files):
        self.page.set_input_files("#upload", files)
        expect(self.page.locator("#first")).to_be_enabled(timeout=10000)

    def download(self, selector="#download"):
        page = self.page
        with page.expect_download(timeout=12000) as result:
            page.click(selector)
        return result.value.path().read_bytes()

    def test_shifted_panel_confirmation(self):
        with pymupdf.open() as doc:
            for shift in (0, 40):
                page = doc.new_page(width=800, height=400)
                for x in (30, 30+shift):
                    page.draw_polyline([(x, 20), (x+500, 20), (x+470, 180), (x, 180)],
                                       closePath=True, fill=(1, 1, 1))
            data = doc.tobytes()
        self.load([dict(name="示例.ai", mimeType="application/pdf", buffer=data)])
        p = self.page
        p.select_option("#mode", "whole")
        p.click("#first")
        self.download()
        p.locator("[data-board='2']").check()
        p.click("#download")
        dialog = p.locator("#panelWarning")
        expect(dialog).to_contain_text("示例.ai · 原画板 2")
        expect(dialog.locator("img")).to_be_visible()
        dialog.get_by_text("返回检查").click()
        expect(dialog).not_to_be_visible()
        self.assertEqual(self.posts, ["export", "export"])
        p.click("#download")
        with pymupdf.open(stream=self.download("#panelWarning .primary"), filetype="pdf") as output:
            self.assertEqual(len(output[1].get_drawings()), 2)

    def test_drag_then_export_one_file_and_first_column(self):
        p = self.page
        p.evaluate("() => { window.showSaveFilePicker = () => { throw Error('unexpected prompt'); }; }")
        self.load([sample("A", 3), sample("B", 3)])
        row = p.locator("#boards tr").first
        row.locator(".name").click()
        p.locator("#editor input[type=text]").last.fill("尾片")
        p.keyboard.press("Escape")
        row.locator("[data-board='3']").check()
        row.locator("article").last.locator(".thumb").drag_to(row.locator(".thumb").first)
        expect(row.locator("article").first.locator("input")).to_have_attribute("data-board", "3")
        expect(row.locator("article").first.locator("input")).to_be_checked()
        expect(p.locator("#detail")).not_to_be_visible()
        expect(p.locator("#boards tr").last.locator("article").first.locator("input")).to_have_attribute("data-board", "1")
        p.click("#first")
        with zipfile.ZipFile(io.BytesIO(self.download())) as archive:
            self.assertEqual(archive.namelist(), ["A.pdf", "A-尾片.pdf", "B.pdf", "B-画板 1.pdf"])
            for name, expected in [("A.pdf", "A page 3"), ("B.pdf", "B page 1")]:
                with pymupdf.open(stream=archive.read(name), filetype="pdf") as doc:
                    self.assertEqual(doc[0].get_text().strip(), expected)
        p.click("#clear")
        p.select_option("#mode", "whole")
        with pymupdf.open(stream=self.download("#boards tr:first-child .quick"), filetype="pdf") as doc:
            self.assertEqual([pg.get_text().strip() for pg in doc], ["A page 3", "A page 1", "A page 2"])
        row.locator(".grip").first.press("ArrowRight")
        row.locator(".name").click()
        expect(p.locator("#editor input[type=text]").nth(1)).to_have_value("尾片")
        p.click("#restore")
        expect(p.locator("#editor input[type=text]").last).to_have_value("尾片")
        p.locator("#editor input[type=number]").last.fill("1")
        p.locator("#editor input[type=number]").last.press("Enter")
        expect(p.locator("#editor input[type=text]").first).to_have_value("尾片")
        with pymupdf.open(stream=self.download("#downloadFile"), filetype="pdf") as doc:
            self.assertEqual([pg.get_text().strip() for pg in doc], ["A page 3", "A page 1", "A page 2"])

    def test_order_validation_and_legacy_jobs(self):
        client = app.test_client()
        def request(orders):
            payload = {
                "files": (io.BytesIO(sample("Order", 3)["buffer"]), "Order.pdf"),
                "format": "PDF", "mode": "whole", "jobs": '[{"3":"last","1":"first"}]',
            }
            if orders is not None:
                payload["orders"] = json.dumps(orders)
            return client.post("/export", data=payload)

        for orders in [[], [[1, 1]], [[3]], [[1, 2]], [[True, 3]], [["1", 3]]]:
            self.assertEqual(request(orders).status_code, 400)
        with pymupdf.open(stream=request(None).data, filetype="pdf") as doc:
            self.assertEqual([pg.get_text().strip() for pg in doc], ["Order page 1", "Order page 3"])

    def test_cross_file_selection_details_and_export(self):
        p = self.page
        self.load([sample("Red", 3), sample("Blue", 1), sample("Rose", 2)])
        expect(p.locator("#boards img").first).to_be_visible()
        expect(p.locator("#boards .preview small").first).to_have_text("101.6 × 50.8 mm")
        p.click("#all")
        expect(p.locator("#boards [data-board]:checked")).to_have_count(6)
        p.click("#first")
        expect(p.locator("#boards [data-board='1']:checked")).to_have_count(3)
        p.click("[data-column='2']")
        expect(p.locator("#boards [data-board]:checked")).to_have_count(5)
        p.fill("#search", "r")
        p.select_option("#operation", "only")
        p.fill("#numbers", "2-3")
        p.press("#numbers", "Enter")
        expect(p.locator("#total")).to_have_text("共选 3 个文件 · 4 个画板")
        expect(p.locator("#status")).to_contain_text("跳过")
        p.fill("#numbers", "4-2")
        p.press("#numbers", "Enter")
        expect(p.locator("#status")).to_contain_text("请输入")
        p.select_option("#operation", "remove")
        p.fill("#numbers", "3")
        p.press("#numbers", "Enter")
        p.fill("#search", "")
        row = p.locator("#boards tr").first
        row.press("Enter")
        expect(p.locator("#detail")).to_be_visible()
        p.locator("#editor input[type=text]").nth(1).fill("侧片")
        expect(p.locator("#detail")).to_be_visible()
        p.keyboard.press("Escape")
        expect(row).to_be_focused()
        p.locator(".name").first.click()
        p.mouse.click(20, 100)
        expect(p.locator("#detail")).not_to_be_visible()
        expect(p.locator(".name").first).to_be_focused()
        p.locator(".file").last.click()
        expect(p.locator("#boards tr")).to_have_count(1)
        p.click("#overview")
        self.assertEqual(self.posts, [])
        p.select_option("#mode", "split")
        with zipfile.ZipFile(io.BytesIO(self.download())) as archive:
            self.assertCountEqual(archive.namelist(), ["Red-侧片.pdf", "Blue-画板 1.pdf", "Rose-画板 2.pdf"])
            with pymupdf.open(stream=archive.read("Red-侧片.pdf"), filetype="pdf") as doc:
                self.assertIn("Red page 2", doc[0].get_text())
        self.assertEqual(self.posts, ["export"])

    def test_large_scope_paginated_and_merged(self):
        p = self.page
        self.load([sample(f"set{i:02}", 2) for i in range(31)])
        expect(p.locator("#boards tr")).to_have_count(12)
        p.click("#first")
        expect(p.locator("#total")).to_have_text("共选 31 个文件 · 31 个画板")
        p.locator("#pages button").last.click()
        expect(p.locator("#boards [data-board]:checked")).to_have_count(12)
        p.fill("#search", "set30")
        p.locator("[data-column='2']").click()
        p.fill("#search", "")
        self.assertEqual(self.posts, [])
        p.select_option("#mode", "whole")
        with zipfile.ZipFile(io.BytesIO(self.download())) as archive:
            self.assertIsNone(archive.testzip())
            self.assertEqual(len(archive.namelist()), 31)
            for i in [0, 29, 30]:
                with pymupdf.open(stream=archive.read(f"set{i:02}.pdf"), filetype="pdf") as doc:
                    self.assertEqual(len(doc), 2 if i == 30 else 1)
                    self.assertIn(f"set{i:02} page 1", doc[0].get_text())
        self.assertEqual(self.posts, ["export", "export"])

    def test_columns_mobile_and_invalid_file(self):
        p = self.page
        p.set_viewport_size({"width": 390, "height": 844})
        self.load([sample("Tall", 15), dict(name="bad.ai", mimeType="application/pdf", buffer=b"bad")])
        expect(p.locator("#details")).to_contain_text("无法读取")
        p.fill("#numbers", "1，9, 13-15")
        p.press("#numbers", "Enter")
        expect(p.locator("#total")).to_have_text("共选 1 个文件 · 5 个画板")
        p.locator("#pages button").last.click()
        expect(p.locator("#boards [data-board]:checked")).to_have_count(4)
        p.select_option("#format", "PLT")
        expect(p.locator("#pltWidth")).to_be_visible()
        expect(p.locator("#mode")).to_be_disabled()
        self.assertTrue(p.evaluate("document.documentElement.scrollWidth === innerWidth"))
        p.select_option("#format", "PDF")
        expect(p.locator("#mode")).to_have_value("both")
        p.click("#directoryToggle")
        p.locator(".file-entry .icon").last.click()
        expect(p.locator("#details")).to_have_text("1 个文件 · 15 个画板")
        self.assertEqual(self.posts, [])


if __name__ == "__main__":
    unittest.main()


