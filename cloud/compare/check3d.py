from pathlib import Path
from playwright.sync_api import sync_playwright
root=Path(__file__).resolve().parents[2]
out=root/'output/parking/release'
site=out/'compare_site'
url='https://fixture.test/fit-cloud/compare/'
def handle(r):
    u=r.request.url.split('?')[0]
    nav=root.parent/'web-platform/dist/web-platform-0.3.0-a6ff58984b1e'
    if 'ecs-quick-nav.' in u:r.fulfill(path=nav/u.split('/')[-1])
    elif u==url:
        html=(site/'index.html').read_text('utf8')
        html=html.replace('</title>','</title><link rel="stylesheet" href="/ecs-quick-nav.css"><script async src="/ecs-quick-nav.js"></script>').replace('<body>','<body><ecs-site-switcher id="ecs-switcher"><a href="/">站点</a></ecs-site-switcher>')
        r.fulfill(content_type='text/html; charset=utf-8',body=html)
    elif u.startswith(url):
        path=site/(u[len(url):] or 'index.html')
        r.fulfill(path=path)
    else:r.fulfill(content_type='application/json',body='{}')
with sync_playwright() as pw:
    b=pw.chromium.launch(channel='chrome',headless=True,args=['--enable-unsafe-swiftshader'])
    for width,offline in [(1440,False),(390,False),(1280,True)]:
        p=b.new_page(viewport={'width':width,'height':844},has_touch=width<960)
        errors=[];req=[]
        p.on('pageerror',lambda e:errors.append(str(e)))
        p.on('console',lambda msg:print(msg.text[:220],flush=True) if msg.type=='error' else None)
        p.on('request',lambda r:req.append(r.url))
        p.set_default_timeout(12000)
        if not offline:p.route('**/*',handle)
        p.goto(((out/'garbage-compare.html').as_uri() if offline else url)+'#B09,F10,H10,A01')
        assert not any('/models/' in u or 'garbage-models/' in u for u in req)
        def settings():
            if width<=960:
                p.click('#sx .sx-more')
                p.locator('[data-car-action] button').nth(1).click()
        def done():
            if width<=960:
                p.click('#toolDone')
                p.wait_for_timeout(300)
        settings()
        p.click('[data-mode="3D"]')
        done()
        p.wait_for_function("document.querySelector('#guide').innerText.includes('旋转')")
        p.wait_for_function("document.querySelectorAll('#legend .material').length===4 && document.querySelector('#cancelRender').hidden",timeout=30000)
        assert len([u for u in req if '.glb' in u])==8
        p.screenshot(path=str(out/f'default-material-{width}.png'))
        p.click('#render')
        p.click('#materialAll')
        assert not p.locator('#legend .material').count()
        assert p.evaluate('document.body.scrollWidth<=innerWidth')
        p.wait_for_timeout(650)
        canvas=p.locator('#scene3d canvas:not(.ear-overlay)')
        p.screenshot(path=str(out/f'quick-{width}.png'))
        pull=p.locator('#pull').bounding_box()
        pos={'x':pull['x']+pull['width']/2,'y':pull['y']+12}
        initial=canvas.screenshot()
        if width<960:
            cdp=p.context.new_cdp_session(p)
            def touch(kind,points):
                cdp.send('Input.dispatchTouchEvent',{'type':kind,'touchPoints':points})
            touch('touchStart',[pos])
            touch('touchMove',[dict(pos,y=pos['y']+130)])
        else:
            p.mouse.move(pos['x'],pos['y']);p.mouse.down()
            p.mouse.move(pos['x'],pos['y']+130,steps=5)
        p.wait_for_timeout(160)
        assert p.locator('#pull').get_attribute('aria-expanded')=='true'
        p.screenshot(path=str(out/f'pull-{width}.png'))
        if width<960:touch('touchEnd',[])
        else:p.mouse.up()
        p.wait_for_timeout(360)
        assert p.locator('#pull').get_attribute('aria-expanded')=='false'
        assert canvas.screenshot()==initial
        p.click('[data-open="looks"]')
        for opt in ('grid','shadows','length','width','height'):
            button=p.locator(f'[data-opt="{opt}"]')
            on=button.get_attribute('aria-pressed')
            button.click()
            assert on!=button.get_attribute('aria-pressed')
            button.click()
        p.click('[data-open="angles"]')
        p.screenshot(path=str(out/f'angles-{width}.png'))
        p.click('[data-cmd="7"]')
        assert p.locator('[data-cmd="7"]').get_attribute('aria-pressed')=='true'
        p.click('[data-open="angles"]')
        p.click('[data-cmd="Home"]')
        if width<960:
            touch('touchStart',[pos])
            touch('touchMove',[dict(pos,y=pos['y']+200)])
            p.wait_for_timeout(120)
            assert p.inner_text('#pullText')=='松开选车'
            touch('touchEnd',[])
        else:p.click('#pull')
        p.wait_for_timeout(320)
        assert p.locator('#libraryPane').is_visible()
        assert p.locator('#catalog .item').count()==12
        p.click('#toolDone')
        p.wait_for_timeout(320)
        assert not p.locator('#toolbox').is_visible()
        p.wait_for_timeout(250)
        before=canvas.screenshot(path=str(out/f'glb-{width}.png'))
        box=canvas.bounding_box()
        x=box['x']+box['width']/2;y=box['y']+box['height']/2
        p.mouse.move(x,y);p.mouse.down();p.mouse.move(x+85,y+55,steps=4);p.mouse.up()
        p.wait_for_timeout(350)
        assert canvas.screenshot()!=before
        def active(k):
            return p.locator(f'[data-short="{k}"]').get_attribute('aria-pressed')=='true'
        canvas.focus()
        for key in ('X','Y','Z','1','3','7'):
            p.keyboard.press('Numpad'+key if key.isdigit() else key.lower())
            assert active(key),key
        p.keyboard.press('x')
        p.keyboard.press('7')
        p.wait_for_timeout(240)
        canvas.screenshot(path=str(out/f'top-{width}.png'))
        box=canvas.bounding_box()
        x=box['x']+box['width']*.46
        y=box['y']+box['height']*.38
        p.mouse.click(x,y)
        toggle=p.locator('#toggleFocus')
        assert toggle.is_visible() and 'F10' in toggle.get_attribute('aria-label')
        toggle.click()
        assert '退出' in toggle.get_attribute('aria-label') and p.input_value('#focus3d')=='F10'
        p.screenshot(path=str(out/f'focus-{width}.png'))
        toggle.click()
        assert not p.input_value('#focus3d') and active('7')
        canvas.focus()
        p.keyboard.press('NumpadDecimal')
        assert p.input_value('#focus3d')=='F10',p.input_value('#focus3d')
        p.keyboard.press('Home')
        assert p.input_value('#focus3d')==''
        p.keyboard.press('7')
        p.mouse.dblclick(x,y)
        assert p.input_value('#focus3d')=='F10',p.input_value('#focus3d')
        p.keyboard.press('3')
        assert active('3') and p.input_value('#focus3d')=='F10'
        p.keyboard.press('Home')
        assert len([u for u in req if '.glb' in u])==8
        settings()
        p.select_option('#focus3d','B09')
        done()
        p.wait_for_function("document.querySelector('#guide').innerText.includes('旋转')")
        p.wait_for_timeout(400)
        canvas.screenshot(path=str(out/f'one-{width}.png'))
        settings()
        p.click('#home3d')
        done()
        assert p.locator('#render').is_visible()
        assert p.locator('#views').is_visible() and not p.locator('#quick #views').count()
        assert p.locator('#views button').count()==4 and not p.locator('[data-go="REAR"]').count()
        p.click('#render')
        assert p.locator('#highAll').is_enabled() and p.locator('#materialAll').is_enabled()
        assert not p.locator('#highOne').is_visible() and not p.locator('#materialOne').is_visible()
        p.screenshot(path=str(out/f'render-{width}.png'))
        p.keyboard.press('Escape')
        p.click('[data-go="SIDE"]')
        assert p.locator('#legend').is_visible() and not p.locator('#quick').is_visible() and p.locator('#views').is_visible()
        assert canvas.count()==0 and not errors,errors
        for view in ['TOP','FRONT','SIDE','3D']:
            p.click(f'[data-go="{view}"]')
            assert p.locator(f'[data-go="{view}"]').get_attribute('aria-pressed')=='true'
        p.wait_for_function("document.querySelector('#guide').innerText.includes('旋转')")
        assert not toggle.is_visible()
        for key,axis in [('3','Y'),('3','Z'),('1','X'),('1','Z'),('7','X')]:
            p.click('[data-open="angles"]')
            p.click(f'[data-cmd="{key}"][data-axis="{axis}"]')
            assert active(key) and active(axis)
        quality=p.locator('#highOne')
        canvas.scroll_into_view_if_needed()
        box=canvas.bounding_box()
        p.mouse.click(box['x']+box['width']*.46,box['y']+box['height']*.38)
        assert p.locator('#render').is_visible()
        p.mouse.click(box['x']+8,box['y']+65)
        assert not quality.is_visible() and p.locator('#render').is_visible()
        p.mouse.click(box['x']+box['width']*.46,box['y']+box['height']*.38)
        p.click('#render')
        assert '显示高模' in quality.inner_text(),quality.inner_text()
        quality.click()
        p.wait_for_function("document.getElementById('highOne').textContent.includes('恢复低模') && !document.getElementById('highOne').disabled")
        assert p.locator('#legend .high').count()==1
        p.screenshot(path=str(out/f'high-{width}.png'))
        p.click('#render')
        quality.click()
        assert not p.locator('#legend .high').count()
        p.click('#render')
        p.click('#highAll')
        p.wait_for_function("document.querySelectorAll('#legend .high').length===4 && document.querySelector('#cancelRender').hidden",timeout=30000)
        p.click('#render')
        p.click('#lowAll')
        assert not p.locator('#legend .high').count() and active('7')
        assert not errors,errors
        p.click('#toggleFocus')
        p.keyboard.press('3')
        p.click('#render')
        p.click('#materialOne')
        p.wait_for_function("document.querySelectorAll('#legend .material').length===1 && !document.querySelector('#materialOne').disabled",timeout=20000)
        p.wait_for_timeout(500)
        p.screenshot(path=str(out/f'material-{width}.png'))
        p.click('#render')
        p.click('#materialOne')
        assert not p.locator('#legend .material').count()
        p.click('#toggleFocus')
        p.click('#render')
        p.click('#materialAll')
        p.wait_for_function("document.querySelectorAll('#legend .material').length===4 && !document.querySelector('#materialAll').disabled",timeout=30000)
        p.wait_for_timeout(400)
        p.screenshot(path=str(out/f'materials-{width}.png'))
        p.click('#render')
        p.click('#materialAll')
        assert not p.locator('#legend .material').count() and not errors,errors
        p.click('[data-open="looks"]')
        for k in ['length','width','height']:p.click('[data-opt="'+k+'"]')
        p.click('[data-open="looks"]')
        p.wait_for_timeout(250)
        p.screenshot(path=str(out/f'dim-{width}.png'))
        assert p.locator('.ear-overlay').is_visible()
        print('3D OK',width,offline,flush=True)
        p.close()
    b.close()
