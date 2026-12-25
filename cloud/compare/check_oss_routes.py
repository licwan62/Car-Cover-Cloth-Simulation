"""Run from a staged application directory with the service dependencies installed."""
from pathlib import Path
import sys
sys.path.insert(0, str(Path.cwd()))
import service,io,json,compare_oss as o
from unittest.mock import patch
from urllib.parse import urlparse,parse_qs
from urllib.error import HTTPError
from unittest.mock import Mock
o.CONFIG=Mock()
o.CONFIG.read_bytes.return_value=b'{"access_key_id":"test","access_key_secret":"test-only"}'
c=service.app.test_client()
base=service.BASE+'compare/models/'
assert len(o.published())==363
with patch.object(service,'urlopen',side_effect=HTTPError('',401,'',{},None)):
 assert c.get(base+next(iter(o.published()))).status_code==401
for role in ('user','admin'):
 with patch.object(service,'urlopen',side_effect=lambda *a,**kw:io.BytesIO(json.dumps(dict(name='compare-fixture',role=role)).encode())):
  for name in o.published():
   r=c.get(base+name)
   assert r.status_code==302 and 'no-store' in r.headers['Cache-Control'] and not r.data,r.status_code
   loc=urlparse(r.headers['Location'])
   assert loc.scheme=='https' and loc.hostname=='vehicle-gallary.oss-cn-hangzhou.aliyuncs.com'
   assert loc.path=='/'+o.PREFIX+name
   assert int(parse_qs(loc.query)['x-oss-expires'][0]) in (59,60)
  assert c.get(base+'A01-0000000000000000.glb').status_code==404
  assert c.get(base+'service.py').status_code==404
  viewer=next((service.ROOT/'compare_site/models').glob('viewer-*.js'))
  assert c.get(base+viewer.name).status_code==200
 print(role,'OK')
