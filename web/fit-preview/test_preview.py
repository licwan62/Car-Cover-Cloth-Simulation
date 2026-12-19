from pathlib import Path
from playwright.sync_api import sync_playwright

out = Path(__file__).resolve().parents[2] / "output/automation"
with sync_playwright() as pw:
    b = pw.chromium.launch(channel="chrome", headless=True)
    p = b.new_page(viewport={"width": 1440, "height": 880})
    p.set_default_timeout(3000)
    errors = []
    p.on("pageerror", lambda e: errors.append(str(e)))
    p.goto((out / "ECS预览.html").as_uri())
    p.wait_for_selector(".tile")
    p.screenshot(path=str(out / "ECS预览.png"))
    p.locator("#q").fill("F-150")
    for i in [0, 1]:
        p.locator(".tile input").nth(i).check()
    p.click("#action")
    print(p.locator("dialog h2").inner_text())
    p.keyboard.press("Escape")
    p.locator("nav button").nth(1).click()
    p.locator("#q").fill("maybach")
    p.locator(".item").first.press("Enter")
    p.click("#try")
    p.locator("#options input").first.check()
    p.click("#go")
    assert "演示排队" in p.locator("#content").inner_text()
    p.locator("tbody tr").first.click()
    p.click("#cancel")
    p.set_viewport_size({"width": 390, "height": 844})
    p.locator("nav button").first.click()
    p.locator(".tile").first.click()
    p.mouse.click(10, 15)
    assert not p.locator("dialog").is_visible()
    assert p.evaluate("document.documentElement.scrollWidth<=innerWidth")
    assert not errors, errors
    b.close()
