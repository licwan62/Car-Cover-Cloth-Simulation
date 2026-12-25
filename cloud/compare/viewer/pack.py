from pathlib import Path
import json,base64,hashlib,shutil,subprocess
here=Path(__file__).resolve().parent
root=here.parents[2]
out=root/'output/parking'
assets=out/'release/compare_site/models'
offline=out/'release/garbage-models'
for folder in (assets,offline):folder.mkdir(exist_ok=True,parents=True)
def key(data):return hashlib.sha256(data).hexdigest()[:16]
def models(high=False,material=False):
    data={}
    for c in json.loads((out/'plan.json').read_bytes())['cars']:
        slot=c['slot']
        src=out/('web3d-material' if material else 'web3d-high' if high else 'web3d')/(slot+'.glb')
        meta=json.loads(src.with_suffix('.json').read_bytes())
        b=src.read_bytes()
        assert meta['source']==c['sha'] and meta['digest']==hashlib.sha256(b).hexdigest()
        name=slot+'-'+key(b)+'.glb'
        (assets/name).write_bytes(b)
        (offline/(name+'.js')).write_bytes(b'window.vehicleModel("'+name.encode()+b'","'+base64.b64encode(b)+b'");')
        data[slot]=name
    return data
if __name__=='__main__':
    models()
