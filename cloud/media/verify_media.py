import json,sqlite3,hashlib,sys,urllib.request
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0,str(Path.cwd()))
mode=sys.argv[1]
if mode=='center':
 rows=sqlite3.connect('/var/lib/product-center/center.sqlite3').execute('select id,digest from preview_oss').fetchall()
 def read(k):
    req=urllib.request.Request('http://127.0.0.1:8796/product-center/preview/'+k+'.webp',headers={'X-Site-User':'workbench:verify'})
    return urllib.request.urlopen(req,timeout=25).read()
elif mode=='cloud':
 import service as s
 rows=json.load(open('/etc/fit-cloud/media.json')).items()
 def read(k):
    group,name=k.split('/')
    with s.app.test_request_context('/fit-cloud/'):
        f=s.pic if group=='images' else s.comparison_preview
        return b''.join(f(name).response)
else:
 from import_delivery import s,command
 rows=[(Path(k).name,h) for k,h in json.loads((Path('/srv/www/car').resolve().parent/'release-manifest.json').read_bytes())['files'].items() if k.startswith('assets/custom-patterns/')]
 def read(k):
    return b''.join(command('/patterns-media/'+k,'GET',lambda:s.pattern_media(k),'verify').response)
def check(item):
 k,h=item
 assert hashlib.sha256(read(k)).hexdigest()==h
 return 1
with ThreadPoolExecutor(4) as pool:
 print(mode,sum(pool.map(check,rows)),flush=True)
