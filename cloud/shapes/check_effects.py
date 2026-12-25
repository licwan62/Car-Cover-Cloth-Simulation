from pathlib import Path
import shutil,json,sys,io,tempfile,zipfile,os
from unittest.mock import patch
from urllib.error import HTTPError
from playwright.sync_api import sync_playwright

root=Path(__file__).resolve().parents[2]
out=root/'output/parking/release'
tmp=tempfile.TemporaryDirectory()
d=Path(tmp.name)
with zipfile.ZipFile(out/'release.zip') as z:z.extractall(d)
shutil.copy(root/'output/fit-release/bundle/assets.json',d)
sys.path[:0]=[str(d),str(root/'cloud')]
os.environ['FIT_HOME']=str(d)
import service as s
(d/'key').write_text('fixture')
c=s.app.test_client()
with patch.object(s,'urlopen',side_effect=HTTPError('',401,'',{},None)):
 assert c.get('/fit-cloud/shapes/data').status_code==401
s.urlopen=lambda *a,**kw:io.BytesIO(b'{"name":"fixture","role":"user"}')
base='https://fixture.test'
nav=root.parent/'web-platform/dist/web-platform-0.3.0-a6ff58984b1e'
assert c.get('/fit-cloud/?model=A01').location=='/fit-cloud/effects/?model=A01'
def handle(r):
    url=r.request.url[len(base):]
    path=url.split('?')[0]
    if 'ecs-quick-nav.' in path:return r.fulfill(path=nav/path.split('/')[-1])
    if path=='/api/v1/cover-fits/resolve':
        q=r.request.post_data_json
        return r.fulfill(json={'total':13,'items':[{'vehicle':{'model':'Camry'},'id':i,'thumbs':{'LEFT':'abc'}} for i in range(q['offset'],min(13,q['offset']+12))]})
    if path.endswith('/assets/abc'):return r.fulfill(path=out/'compare_site/B09.webp')
    if path.startswith('/fit-cloud/compare/models/') and path.endswith('.glb'):
        return r.fulfill(path=out/'compare_site/models'/path.split('/')[-1])
    if path.startswith('/fit-cloud/'):
        res=c.get(url)
        body=res.data
        if res.mimetype=='text/html':
            body=body.replace(b'</title>',b'</title><link rel="stylesheet" href="/ecs-quick-nav.css"><script async src="/ecs-quick-nav.js"></script>').replace(b'<body>',b'<body><ecs-site-switcher id="ecs-switcher"></ecs-site-switcher>')
        return r.fulfill(status=res.status_code,body=body,content_type=res.content_type)
    r.fulfill(json={})
with sync_playwright() as pw:
    b=pw.chromium.launch(channel='chrome',headless=True,args=['--enable-unsafe-swiftshader'])
    for width in [1440,390,320]:
        p=b.new_page(viewport={'width':width,'height':844},has_touch=width<960)
        p.set_default_timeout(3500)
        errors=[]
        p.on("pageerror",lambda e:errors.append(str(e)))
        p.route('**/*',handle)
        for path,title in [('effects','套车效果'),('shapes','耳位分析'),('compare','3D 展示台')]:
            p.goto(base+'/fit-cloud/'+path+'/')
            p.wait_for_timeout(650)
            assert title in p.locator('.sx-title').first.inner_text()
            print(width,path,p.locator('.sx-title').all_inner_texts(),p.evaluate('document.documentElement.scrollWidth'),p.locator('body').inner_text()[:70],flush=True)
            p.screenshot(path=out/f'{path}{width}.png')
            assert p.evaluate('document.documentElement.scrollWidth')<=width
            if path=='effects':
                assert p.locator('.fit-card').count()==12
                p.locator('#pager button').last.click()
                p.wait_for_function('document.querySelectorAll(".fit-card").length===1')
                assert p.locator('#entryLinks a').count()>=4
                if width>=960:p.locator('#tabs button').nth(1).click()
                else:
                    p.locator('.sx-title').first.click()
                    p.get_by_text('模型审核',exact=False).locator('visible=true').first.click()
                p.wait_for_function('location.search.includes("tab=models")')
        assert not errors,errors
        p.close()
    b.close()
