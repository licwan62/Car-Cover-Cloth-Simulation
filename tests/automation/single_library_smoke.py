"""Read-only browser smoke checks for the migrated library and URL import form."""

import csv
from pathlib import Path

from playwright.sync_api import sync_playwright

root = Path(__file__).resolve().parents[2]
out = root / "output/automation"
with sync_playwright() as pw:
    b = pw.chromium.launch(channel="chrome", headless=True)
    page = b.new_page(viewport={"width": 1480, "height": 900}, accept_downloads=True)
    issues = []
    page.on("pageerror", lambda err: issues.append(str(err)))
    page.set_default_timeout(7000)
    page.goto("http://127.0.0.1:8765/#models")
    page.wait_for_selector("#cars tr")
    page.locator("#q").fill("Maybach")
    page.wait_for_function(
        "Array.from(document.querySelectorAll('#cars img')).every(img=>img.naturalWidth>0)"
    )
    assert page.locator("#cars tr").count() >= 2
    page.screenshot(path=str(out / "single-library.png"))
    page.locator("#cars tr").filter(
        has_text="2022 Mercedes-Benz S-Class Maybach"
    ).first.click()
    assert "mpgs.studio" in page.locator("#inside").inner_text()
    page.locator(".vehicleView").first.click()
    assert page.locator("#drawer").is_visible()
    assert (
        page.locator("#vid").input_value()
        == "Mercedes-Benz S-Class Maybach Sedan 2021-2026 US"
    )
    with page.expect_download(timeout=20000) as d:
        page.locator("#inside a[download]").click()
    assert d.value.path().stat().st_size > 1000000
    page.screenshot(path=str(out / "single-details.png"))
    page.mouse.click(40, 200)
    assert not page.locator("#drawer").is_visible()
    page.locator("#importVehicle").click()
    page.wait_for_selector("#sfCar option", state="attached")
    page.locator("#sfYear").fill("2022")
    page.locator("#sfFind").fill("maybach")
    page.locator("#sfCar").select_option(
        "Mercedes-Benz S-Class Maybach Sedan 2021-2026 US"
    )
    assert page.locator("#sfSend").is_enabled()
    page.locator("#sfUrl").fill(
        "https://sketchfab.com/3d-models/mercedes-benz-maybach-2022-979f37a878f04b2a8d888b62ea6027e9"
    )
    page.screenshot(path=str(out / "single-import.png"))
    page.keyboard.press("Escape")
    page.locator("#overview [data-f=audit]").click()
    count = int(page.locator("#overview [data-f=audit]").inner_text().split()[-1])
    with page.expect_download() as q:
        page.locator("#modelReview").click()
    with q.value.path().open(encoding="utf-8-sig", newline="") as f:
        assert len(list(csv.DictReader(f))) == count
    page.locator("#q").fill("Frontier")
    page.locator("#cars tr").first.click()
    assert "Crew 5" in page.locator("#inside").inner_text()
    page.keyboard.press("Escape")
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    page.locator("#importVehicle").click()
    page.mouse.click(3, 250)
    assert not page.locator("#drawer").is_visible()
    assert not issues, issues
    print("Verified URL form, links, preview, downloads, pending", count)
    b.close()
