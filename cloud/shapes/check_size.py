from pathlib import Path
from playwright.sync_api import sync_playwright
from urllib.parse import unquote,urlparse
import json
root=Path.cwd()
d=root.parent/'all_cars_data/work/website/mobile-compact/car'
out=root/'output/parking/release'
def handle(route):
 u=unquote(urlparse(route.request.url).path)
 if u=='/fit-cloud/shapes/links.js':return route.fulfill(path=out/'links.js')
 if u=='/fit-cloud/shapes/data' and '?id=' in route.request.url:
  mid=route.request.url.split('?id=')[1]
  return route.fulfill(json={'models':[m for m in json.loads((out/'detail-test.json').read_bytes()) if m['id']==mid]})
 if u=='/fit-cloud/shapes/data':return route.fulfill(path=out/'brief-test.json')
 if u.startswith('/fit-cloud/compare/'):return route.fulfill(path=out/'compare_site'/(u[len('/fit-cloud/compare/'):] or 'index.html'))
 if u.startswith('/car/'):
  path=d/u[5:]
  if path.name=='size-match.html':
   html=path.read_text(encoding='utf8').replace('<meta charset=', '<script defer src="/fit-cloud/shapes/links.js"></script><meta charset=',1)
   return route.fulfill(content_type='text/html; charset=utf-8',body=html)
  if path.is_file():return route.fulfill(path=path)
 return route.fulfill(status=404,body='')
with sync_playwright() as pw:
 b=pw.chromium.launch(channel='chrome',headless=True,args=['--enable-unsafe-swiftshader'])
 for w in [390,1440,320]:
  p=b.new_page(viewport={'width':w,'height':880})
  p.set_default_timeout(4000)
  p.on('pageerror',lambda e:print(str(e)[:130]))
  p.route('**/*',handle)
  p.goto('https://fixture.test/car/size-match.html?view=full&q=Toyota%20Camry')
  p.wait_for_timeout(1900)
  print(w,p.evaluate("['VehicleImages' in window && VehicleImages.earAttached,...['[data-model-card]','[data-vehicle-detail]','[data-vehicle3d]'].map(k=>document.querySelectorAll(k).length),document.body.scrollWidth]"))
  print(p.locator('body').inner_text()[:180])
  p.screenshot(path=str(out/f'size-{w}.png'))
  mark=p.locator('[data-vehicle3d="B09"]').first
  assert mark.is_visible()
  assert p.evaluate('document.body.scrollWidth<=innerWidth')
  if w<500:
   p.locator('[data-open-model]').first.click()
   p.wait_for_selector('.model-detail-sheet [data-vehicle3d]:visible')
   thumb=p.locator('[data-root-arc="B09"] svg:visible').first
   thumb.wait_for()
   thumb.scroll_into_view_if_needed()
   p.wait_for_timeout(450)
   p.screenshot(path=str(out/f'thumb-{w}.png'))
   assert '2401 mm' in thumb.text_content() and '92.56%' in thumb.text_content()
   p.keyboard.press('Escape')
  else:
   mark.locator('xpath=ancestor::tr').locator('.record-brand').click()
   p.wait_for_selector('[data-ear-info] [data-vehicle3d]')
   thumb=p.locator('[data-root-arc="B09"] svg:visible').first
   thumb.wait_for()
   thumb.scroll_into_view_if_needed()
   p.wait_for_timeout(450)
   p.screenshot(path=str(out/f'thumb-{w}.png'))
   assert '2401 mm' in thumb.text_content() and '92.56%' in thumb.text_content()
   p.keyboard.press('Escape')
  p.wait_for_timeout(350)
  mark.click()
  p.wait_for_selector('#showcase')
  p.wait_for_function("document.querySelector('#guide').textContent.includes('旋转')")
  assert p.locator('#comparison tr').count()==1
  p.screenshot(path=str(out/f'showcase-{w}.png'))
  print('PASS',w)
  p.close()
 b.close()
