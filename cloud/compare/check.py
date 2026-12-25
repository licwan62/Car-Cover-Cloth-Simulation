from pathlib import Path
from playwright.sync_api import sync_playwright
import csv,json
root=Path(__file__).resolve().parents[2]
out=root/'output/parking/release'
site=out/'compare_site'
nav=root.parent/'web-platform/dist/web-platform-0.3.0-a6ff58984b1e'
url='https://fixture.test/fit-cloud/compare/'
html=(site/'index.html').read_text('utf8')
assert all(s not in html for s in ('vehicle-library/','"note":','file_sha256','.blend','D:\\'))
html=html.replace('</title>','</title><link rel="stylesheet" href="/ecs-quick-nav.css"><script async src="/ecs-quick-nav.js"></script>').replace('<body>','<body><ecs-site-switcher id="ecs-switcher"><a href="/">站点</a></ecs-site-switcher>')
def handle(r):
    u=r.request.url.split('?')[0]
    if u==url:r.fulfill(content_type='text/html; charset=utf-8',body=html)
    elif 'ecs-quick-nav.' in u:r.fulfill(path=nav/u.split('/')[-1])
    elif u.endswith('.webp'):r.fulfill(path=site/u.split('/')[-1])
    else:r.fulfill(content_type='application/json',body='{}')
with sync_playwright() as pw:
    b=pw.chromium.launch(channel='chrome',headless=True)
    for width in (1440,390,320):
        p=b.new_page(viewport={'width':width,'height':900},has_touch=width<500)
        errors=[]
        p.on('pageerror',lambda e:errors.append(str(e)))
        p.set_default_timeout(2400)
        p.route('**/*',handle)
        p.goto(url+'#B09,F10,H10,A01')
        p.wait_for_timeout(440)
        p.screenshot(path=str(out/f'screen-{width}.png'),full_page=True)
        print(width,p.locator('html').get_attribute('data-workspace'),p.locator('#pickCount').inner_text(),p.evaluate('document.body.scrollWidth'),errors,flush=True)
        assert p.evaluate('document.body.scrollWidth<=innerWidth')
        assert p.locator('#comparison tr').count()==4
        if width<960:
            assert not p.locator('#catalog').is_visible()
            p.click('#sx .sx-more')
            p.wait_for_timeout(300)
            p.screenshot(path=str(out/f'more-{width}.png'))
            p.locator('[data-car-action] button').first.click()
            p.wait_for_timeout(300)
            print('tools',p.evaluate('''[document.querySelector("#toolbox").open,history.state]'''),errors,flush=True)
            p.screenshot(path=str(out/f'picker-{width}.png'))
        p.click('#catalog .item')
        p.locator('#catalog .item').nth(1).click()
        assert not p.locator('#drawer').is_visible()
        assert p.locator('#comparison tr').last.get_attribute('data-slot')=='A02'
        p.locator('#catalog .item').nth(1).click()
        p.click('#catalog .item')
        if width<960:
            p.click('#toolDone')
            p.wait_for_timeout(300)
        p.locator('#drawing').click()
        assert 'mm' in p.inner_text('#guide')
        def settings():
            if width<960:
                p.click('#sx .sx-more')
                p.locator('[data-car-action] button').nth(1).click()
                p.wait_for_timeout(300)
        def done():
            if width<960:
                p.click('#toolDone')
                p.wait_for_timeout(300)
        settings()
        p.click('[data-mode="TOP"]')
        p.select_option('#align','1')
        p.click('[data-layout="rows"]')
        if width<960:p.screenshot(path=str(out/f'settings-{width}.png'))
        done()
        assert '长 4,895 mm' in p.text_content('#drawing') and '宽 2,142 mm' in p.text_content('#drawing')
        p.screenshot(path=str(out/f'rows-{width}.png'),full_page=True)
        settings()
        p.click('[data-mode="FRONT"]')
        assert '宽 2,142 mm' in p.text_content('#drawing') and '长 4,895 mm' not in p.text_content('#drawing')
        p.click('[data-mode="SIDE"]')
        p.select_option('#marks','both')
        assert '高 1,474 mm' in p.text_content('#drawing') and '长 4,895 mm' in p.text_content('#drawing')
        p.select_option('#marks','up')
        assert '长 4,895 mm' not in p.text_content('#drawing')
        if width<960:
            p.go_back()
            p.wait_for_timeout(350)
            assert not p.locator('#toolbox').is_visible() and p.url.endswith(';up')
        else: assert p.url.endswith(';up')
        p.click('#comparison [data-base="F10"]')
        p.reload()
        p.wait_for_timeout(300)
        assert p.locator('#comparison tr').first.get_attribute('data-slot')=='F10'
        assert p.locator('#align').input_value()=='1' and p.locator('#marks').input_value()=='up'
        assert not p.locator('#vehicle-app #q').is_visible()
        p.evaluate('window.scrollTo(0,0)')
        p.wait_for_timeout(400)
        if width<960:
            p.click('#sx .sx-more')
            p.locator('[data-car-action] button').first.click()
            p.click('#clear')
            p.fill('#q','H16')
        else:
            p.locator('#sx .sx-search input').fill('H16')
            p.click('#clear')
        p.wait_for_function("document.querySelector('#catalog .item')?.dataset.slot==='H16'")
        pick=p.locator('#catalog .item').first
        pick.press('Enter')
        assert not p.locator('#drawer').is_visible() and pick.get_attribute('aria-pressed')=='true'
        pick.click()
        assert not p.locator('#drawer').is_visible() and pick.get_attribute('aria-pressed')=='false'
        done()
        p.goto(url+'#F10,B09,H10,A01;TOP;rows;1')
        if width<960:
            p.click('#sx .sx-more')
            p.locator('[data-car-action] button').first.click()
            p.wait_for_timeout(300)
        p.wait_for_function("document.querySelectorAll('#comparison tr[data-slot]').length===4")
        item=p.locator('#catalog .detail').first
        assert item.get_attribute('data-slot')=='H16'
        item.press('Enter')
        p.wait_for_timeout(85)
        moving="getComputedStyle(document.querySelector('#drawer')).transform"
        assert p.evaluate(moving)!='none'
        p.wait_for_timeout(260)
        p.screenshot(path=str(out/f'drawer-{width}.png'))
        assert p.locator('#drawer').is_visible()
        p.locator('#inside .wp-layer-body h2').click()
        p.go_back()
        p.wait_for_timeout(55)
        assert p.evaluate(moving)!='none' and p.evaluate("!document.querySelector('#drawer').open")
        p.wait_for_timeout(300)
        assert not p.locator('#drawer').is_visible()
        assert item.evaluate('(el)=>el===document.activeElement')
        item.click()
        p.wait_for_timeout(100)
        p.mouse.click(3,5)
        p.wait_for_timeout(300)
        assert not p.locator('#drawer').is_visible()
        p.emulate_media(reduced_motion='reduce')
        item.press('Enter')
        assert p.evaluate(moving)=='none'
        p.keyboard.press('Escape')
        p.wait_for_timeout(300)
        assert not p.locator('#drawer').is_visible()
        done()
        if width<960:p.click('#sx .sx-more')
        with p.expect_download() as d:p.click('#download' if width>=960 else '[data-car-action] button:last-child')
        rows=list(csv.reader(d.value.path().read_text('utf-8-sig').splitlines()))
        assert [x[0] for x in rows[1:]]==['F10','B09','H10','A01'] and rows[2][8:11]==['285','8','-226']
        if width>=960:p.click('#similar')
        settings()
        p.locator('html').evaluate("e=>e.dataset.siteTheme='dark'")
        p.click('[data-layout="overlay"]')
        done()
        p.screenshot(path=str(out/f'dark-{width}.png'),full_page=True)
        p.goto(url+'#C01,H15')
        p.wait_for_function("document.querySelectorAll('#comparison tr[data-slot]').length===2")
        assert p.locator('#comparison tr').first.get_attribute('data-slot')=='C01'
        assert not errors,errors
        p.close()
    b.close()



