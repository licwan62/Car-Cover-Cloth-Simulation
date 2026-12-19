"""Read-only smoke test against a running workbench with its local catalog."""

from playwright.sync_api import sync_playwright

with sync_playwright() as p:
    browser = p.chromium.launch(channel="chrome", headless=True)
    page = browser.new_page(viewport={"width": 1440, "height": 940})
    errors = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.goto("http://127.0.0.1:8765/")
    page.wait_for_function(
        "document.querySelector('#status').textContent.includes('辆车')", timeout=200000
    )
    page.locator("#libraryTab").click()
    page.locator("#assets tr").first.wait_for()
    page.locator("#assets tr").first.click()
    assert page.locator("#drawer").is_visible()
    page.keyboard.press("Escape")
    page.locator("#setupTab").click()
    page.locator("#cars tr").first.wait_for()
    page.locator("#q").fill("2015 Ford F-150 Lariat Super Cab")
    row = page.locator("#cars tr").first
    row.focus()
    page.keyboard.press("Enter")
    assert page.locator("#drawer").is_visible()
    page.locator("#inside h2").click()
    assert page.locator("#drawer").is_visible()
    page.keyboard.press("Escape")
    page.wait_for_function("document.activeElement.tagName==='TR'")
    row.click()
    page.mouse.click(20, 180)
    assert not page.locator("#drawer").is_visible()
    page.locator("#pq").fill("PKL_HAIL")
    page.locator("#patterns input:enabled").first.check()
    row.locator("input").check()
    assert page.locator("#run").is_enabled()
    page.locator("#tasksTab").click()
    assert not page.locator("#compare, #resultsTab").count()
    completed = page.locator(".task").filter(has_text="完成")
    if completed.count() >= 2:
        completed.nth(0).click()
        page.wait_for_function("document.querySelector('#plate img')?.naturalWidth>0")
        first = page.locator("#plate img").get_attribute("src")
        completed.nth(1).click()
        page.wait_for_function("document.querySelector('#plate img')?.naturalWidth>0")
        assert page.locator("#plate img").get_attribute("src") != first
        page.click("#enlarge")
        assert page.locator("#zoom").is_visible()
        page.keyboard.press("Escape")
        page.fill("#jq", "no-vehicle-with-this-identity")
        assert not page.locator("#plate img").count()
        page.fill("#jq", "")
        assert page.locator("#plate img").count() == 1
    page.click("#theme")
    assert page.locator("html").get_attribute("data-theme") == "dark"
    page.click("#theme")
    for key in ["models", "patterns"]:
        assert page.locator(f'#tasks [data-folder="{key}"]').is_visible()
    page.set_viewport_size({"width": 390, "height": 850})
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    page.locator("#setupTab").click()
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    assert not errors, errors
    browser.close()
    print("Workbench smoke test passed")
