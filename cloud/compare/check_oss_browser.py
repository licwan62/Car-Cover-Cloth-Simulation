"""Check real browser-to-private-OSS transfers without needing a workstation login."""
import json, subprocess, re
from pathlib import Path
from playwright.sync_api import sync_playwright
out=Path(__file__).resolve().parents[2]/'output/parking/release'
base='https://47.118.61.79/fit-cloud/compare/'
bucket='vehicle-gallary'
prefix='fit-cloud/compare/glb-v1/'
names=json.loads((out/'compare_models.json').read_bytes())
urls={}
for name in names:
    if name[:3] not in ('B09','F10','H10','A01'):continue
    data=subprocess.check_output(['ossutil','presign','oss://'+bucket+'/'+prefix+name,'--region','cn-hangzhou','-e','oss-cn-hangzhou.aliyuncs.com','--expires-duration','60s'])
    urls[name]=re.search(rb'https://vehicle-gallary\.[^\s]+',data)[0].decode()
def handle(route):
    name=route.request.url.split('#')[0][len(base):] or 'index.html'
    if name.endswith('.glb'):
        route.fulfill(status=302,headers={'Location':urls[Path(name).name],'Referrer-Policy':'no-referrer','Cache-Control':'private, no-store'},body='')
    else:route.fulfill(path=out/'compare_site'/name)
with sync_playwright() as pw:
    b=pw.chromium.launch(channel='chrome',headless=True,args=['--enable-unsafe-swiftshader'])
    p=b.new_page()
    results=[]
    p.route(base+'**',handle)
    p.on('response',lambda r:results.append((r.status,r.headers.get('access-control-allow-origin'))) if 'aliyuncs.com/' in r.url else None)
    p.goto(base+'#B09,F10,H10,A01;3D;overlay;0')
    p.wait_for_function("document.querySelector('#guide').innerText.includes('旋转') || document.querySelector('#guide').innerText.includes('未能')",timeout=18000)
    print(results,p.inner_text('#guide'))
    p.wait_for_function("document.querySelectorAll('#legend .material').length===4 && document.querySelector('#cancelRender').hidden",timeout=30000)
    assert len(results)==8 and all(status==200 for status,_ in results) and '旋转' in p.inner_text('#guide')
    p.click('#render')
    p.click('#highAll')
    p.wait_for_function("document.querySelectorAll('#legend .high').length===4",timeout=30000)
    assert len(results)==12 and all(status==200 for status,_ in results)
    p.click('#render')
    p.click('#lowAll')
    assert not p.locator('#legend .high').count()
    print('OSS high and low OK')
    p.click('#render')
    p.click('#materialAll')
    p.wait_for_function("document.querySelectorAll('#legend .material').length===4",timeout=30000)
    assert len(results) in (12,16) and all(status==200 for status,_ in results)
    print('Material OSS OK')
    b.close()
