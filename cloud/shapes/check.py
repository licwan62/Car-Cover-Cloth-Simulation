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
shutil.copytree(root/'output/fit-release/bundle/images',d/'images')
shutil.copytree(out/'compare_site/models',d/'compare_site/models',dirs_exist_ok=True)
sys.path[:0]=[str(d),str(root/'cloud')]
os.environ['FIT_HOME']=str(d)
import service as s
(d/'key').write_text('fixture')
c=s.app.test_client()
with patch.object(s,'urlopen',side_effect=HTTPError('',401,'',{},None)):
 assert c.get('/fit-cloud/shapes/data').status_code==401
s.urlopen=lambda *a,**kw:io.BytesIO(b'{"name":"fixture","role":"user"}')
base='https://fixture.test'
data=c.get('/fit-cloud/shapes/data').get_json()['models']
(out/'detail-test.json').write_text(json.dumps(data),encoding='utf8')
assert len(c.get('/fit-cloud/shapes/data?id='+data[0]['id']).get_json()['models'])==1
assert len(data)==121
cam=next(m for m in data if m['slot']=='B09')
print(cam['name'],cam['shape']['offset'],len([r for r in data if r['shape'].get('front')]),flush=True)
assert all(not r['shape'].get('front') or r['shape']['outer']>r['shape']['offset']==r['shape']['base'] for r in data)
def device(action,**kw):
 return c.post('/fit-cloud/device',headers={'X-Station':'fixture'},json=dict(action=action,**kw))
with s.connect() as db:s.delta.request_sync(db,'fixture')
plan=device('relay').get_json()
assert len(plan['shape_keys'])==121
def commit(sha):
 return device('delta',id=plan['id'],commit=True,engine=plan['engine'],a0=plan['a0'],models={},patterns={},shapes={cam['id']:dict(cam['shape'],file=sha)})
assert commit('bad').status_code==409
assert commit(cam['sha']).status_code==200
assert device('relay').status_code==200
(out/'brief-test.json').write_bytes(c.get('/fit-cloud/shapes/data?brief=1').data)
def handle(route):
 path=route.request.url[len(base):]
 if path.startswith('/car/'):
  route.fulfill(content_type='text/html; charset=utf-8',body='''<body><div id="sx"><dialog open class="sx-panel"><div class="sx-content"></div></dialog></div><div data-vehicle-photos><select><option title="Toyota Camry Sedan 2018-2024 US">2020</option></select></div><dialog open><nav class="case-links"><a href="size-match.html?q=2020%20Toyota%20Camry">车型</a></nav></dialog><script src="/fit-cloud/shapes/links.js"></script></body>''')
  return
 if path.endswith('.glb'):route.fulfill(path=out/'compare_site/models'/Path(path).name);return
 r=c.get(path)
 route.fulfill(status=r.status_code,body=r.data,content_type=r.content_type)
 r.close()
with sync_playwright() as pw:
 b=pw.chromium.launch(channel='chrome',headless=True,args=['--enable-unsafe-swiftshader'])
 for w in [1440,390,320]:
  p=b.new_page(viewport={'width':w,'height':850});p.set_default_timeout(4000)
  errors=[];p.on('pageerror',lambda e:errors.append(str(e)))
  p.route('**/*',handle)
  p.goto(base+'/fit-cloud/shapes/')
  p.wait_for_selector('#rows tr[data-id]')
  if w==1440:
   with p.expect_download() as dl:p.click('#export')
   dl.value.save_as(out/'vehicle-shapes.csv')
   import csv
   rows=list(csv.reader((out/'vehicle-shapes.csv').open(encoding='utf-8-sig')))
   assert len(rows)==122 and all(len(row)==len(rows[0]) for row in rows)
   for m in data:
    r=m['shape']
    assert 'side_pct' not in r and 'face_pct' not in r
    if not r.get('arc'):continue
    import math
    assert r['arc']==round(sum(s['arc'] for s in r['sides'])/2)
    for side in r['sides']:
     assert side['path'][-1]==[side['root'],side['front']]
     assert abs(sum(map(math.dist,side['path'],side['path'][1:]))-side['arc'])<1
  p.fill('#search','B09')
  p.locator('#rows tr').first.press('Enter')
  p.wait_for_selector('#inside > svg')
  assert p.evaluate('document.body.scrollWidth<=innerWidth')
  p.screenshot(path=str(out/f'ear-{w}.png'))
  assert p.locator('#inside > svg').count()==1
  if w==1440:
   sheet=b.new_page(viewport={'width':520,'height':1800},device_scale_factor=2)
   sheet.set_content('<body style="margin:0;font:600 20px Arial;background:#eef3f9"><main style="padding:16px">B09　2020 Toyota Camry Sedan'+p.locator('#inside > svg').evaluate_all("els=>els.map(e=>e.outerHTML).join('')")+'</main></body>')
   sheet.locator('main').screenshot(path=str(out/'B09-root.png'))
   sheet.close()
  p.click('#inside nav a')
  p.wait_for_function("document.querySelector('#scene3d .ear-overlay:not([hidden])') && document.querySelector('#guide').innerText.includes('白点镜根')")
  p.wait_for_timeout(450)
  p.screenshot(path=str(out/f'ear3d-{w}.png'))
  p.goto(base+'/car/size-match.html')
  p.wait_for_function("document.querySelectorAll('[data-ear-info] a[href*=id]').length>=2")
  assert p.locator('[data-ear-nav]').count()==1
  assert not errors,errors
  print('PASS',w,flush=True)
  p.close()
 b.close()
