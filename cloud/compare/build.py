from pathlib import Path
from viewer.pack import models, key, offline
import subprocess
import json,hashlib,base64,zipfile
here=Path(__file__).resolve().parent
root=here.parents[1]
output=root/'output/parking/release'
site=output/'compare_site'
site.mkdir(parents=True,exist_ok=True)
plan=json.loads((root/'output/parking/plan.json').read_bytes())
records=[]
models_source=json.loads((root/'output/fit-release/bundle/assets.json').read_bytes())['models']
geometry=root/'output/parking/geometry'
measurements=json.loads((geometry/'measurements.json').read_bytes())
glbs=models()
high=models(high=True)
materials=models(material=True)
view=here/'viewer'
bundle=output/'viewer.js'
subprocess.run(['node','-e', '''require("esbuild").buildSync({entryPoints:["viewer.js"],bundle:true,platform:"browser",format:"iife",globalName:"VehicleViewer",minify:true,outfile:process.argv[1]})''',str(bundle)],cwd=view,check=True)
code=bundle.read_bytes()
for notice in ['three/LICENSE','gltfpack/LICENSE.md']:
    code+=b'\n/*'+(view/'node_modules'/notice).read_bytes()+b'*/'
viewer='viewer-'+key(code)+'.js'
(site/'models'/viewer).write_bytes(code)
(offline/viewer).write_bytes(code)

diagram=(here.parent/'shapes/diagram.js').read_text('utf-8-sig')
template=(here/'index.in.html').read_text(encoding='utf8')
for item in plan['cars']:
    # Only comparison fields may leave the workstation.
    data={k:item[k] for k in ('slot','name','dims','size','method','market','reference','reference_mm','reference_size','id','review')}
    folder=root/'blender/vehicle-library'/data['id']
    manifest=json.loads((folder/'asset.json').read_bytes())
    assert manifest['file_sha256']==item['sha'] and manifest['id']==item['id']
    group=next(row for row in plan['rows'] if row[0]==item['row'])
    data.update(material=materials[item['slot']],glb=glbs[item['slot']],high=high[item['slot']],series=group[1],type=group[2],date=plan['date'],photo=data['slot']+'.webp')
    model=models_source.get(data['id'],{})
    candidates=model.get('vehicle_candidates',[])
    match=next((v for v in candidates if v['id']==model.get('vehicle_id')),candidates[0] if len(candidates)==1 else {})
    data['matchQuery']=' '.join(filter(None,[match.get('make'),match.get('model')]))
    row=measurements[data['id']]
    assert row['file']==item['sha']
    data['shape']={k:row.get(k) for k in ('front','offset','arc','sides','body_pct','center','body','outline')}
    data['profiles']=json.loads((root/'output/parking/fast/profiles'/(data['slot']+'.json')).read_bytes())
    (site/data['photo']).write_bytes((folder/'side.webp').read_bytes())
    records.append(data)
assert len(set(r['slot'] for r in records))==len(records)==121
def page():
    return template.replace('__DIAGRAM__',diagram).replace('__VIEWER__',viewer).replace('__PLATFORM__',(here/'platform-0.2.0.css').read_text('utf8')).replace('__STYLE__',(here/'compare.css').read_text('utf8')).replace('__RECORDS__',json.dumps(records,ensure_ascii=False,separators=(',',':')).replace('<','\\u003c'))
(site/'index.html').write_text(page(),encoding='utf8',newline='\n')
for r in records:
    r['photo']='data:image/webp;base64,'+base64.b64encode((site/r['photo']).read_bytes()).decode()
(output/'garbage-compare.html').write_text(page(),encoding='utf8',newline='\n')
files={'service.py':here.parent/'service.py','index.html':here.parent/'index.html','compare_site/index.html':site/'index.html'}
files.update({'compare_site/'+r['slot']+'.webp':site/(r['slot']+'.webp') for r in records})
files['compare_site/models/'+viewer]=site/'models'/viewer
files['cloud_store.py']=here.parent/'cloud_store.py'
files['compare_oss.py']=here.parent/'compare_oss.py'
files['compare_models.json']=output/'compare_models.json'
files['compare_models.json'].write_text(json.dumps(sorted(set(glbs.values())|set(high.values())|set(materials.values())),indent=2),encoding='utf8')
for name in ['measurements.json','slots.json']:files['shapes/'+name]=geometry/name
files['shapes/links.js']=output/'links.js'
files['shapes/links.js'].write_text((here.parent/'shapes/links.js').read_text('utf8').replace('__DIAGRAM__',diagram),encoding='utf8')
files['shapes/index.html']=output/'ledger.html'
files['shapes/index.html'].write_text((here.parent/'shapes/index.html').read_text('utf8').replace('__DIAGRAM__',diagram),encoding='utf8')
digest=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
with zipfile.ZipFile(output/'release.zip','w',zipfile.ZIP_DEFLATED) as z:
    for name,p in files.items():z.writestr(name,p.read_bytes())
    z.writestr('SHA256SUMS',''.join(f'{digest(p)}  {name}\n' for name,p in files.items()))
print('release',digest(output/'release.zip'),len(files),'web',digest(site/'index.html'))
