"""Blender background export of the parking plan. No materials, paths or user data."""
import bpy, numpy as np
import sys, subprocess, json, struct, hashlib, time, os
from pathlib import Path

here=Path(__file__).resolve().parent
root=here.parents[2]
material='--material' in sys.argv
high='--high' in sys.argv
work=Path(sys.argv[sys.argv.index('--parking-stage')+1]) if '--parking-stage' in sys.argv else root/'output/parking'
out=work/('web3d-material' if material else 'web3d-high' if high else 'web3d')
out.mkdir(parents=True,exist_ok=True)
cars=json.loads((work/'plan.json').read_bytes())['cars']
slots=sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else []
if slots[:1]==['--parking-stage']:slots=slots[2:]
if material:slots.remove('--material')
if high:slots.remove('--high')
packer=here/'node_modules/gltfpack/cli.js'

def raw_glb(pos,nor,tri):
    views=[]
    acc=[]
    payload=bytearray()
    for a in (pos,nor,tri):
        views.append(dict(buffer=0,byteOffset=len(payload),byteLength=a.nbytes))
        payload.extend(a.tobytes())
        acc.append(dict(bufferView=len(acc),componentType=5125 if a is tri else 5126,
                        count=a.size if a is tri else len(a),type='SCALAR' if a is tri else 'VEC3'))
    acc[0].update(min=pos.min(0).tolist(),max=pos.max(0).tolist())
    doc=dict(asset=dict(version='2.0'),scene=0,scenes=[dict(nodes=[0])],nodes=[dict(mesh=0)],
             meshes=[dict(primitives=[dict(attributes=dict(POSITION=0,NORMAL=1),indices=2)])],
             accessors=acc,bufferViews=views,buffers=[dict(byteLength=len(payload))])
    data=json.dumps(doc,separators=(',',':')).encode()
    data+=b' '*(-len(data)%4)
    return struct.pack('<4sIIII',b'glTF',2,28+len(data)+len(payload),len(data),0x4e4f534a)+data+struct.pack('<II',len(payload),0x004e4942)+payload

def export(c):
    src=root/c['file']
    with src.open('rb') as f:
        assert hashlib.file_digest(f,'sha256').hexdigest()==c['sha']
    bpy.ops.wm.read_factory_settings(use_empty=True)
    with bpy.data.libraries.load(str(src),link=True) as (_,dst):
        dst.objects=[c['name']]
    obj=dst.objects[0]
    assert obj.get('model_asset_id')==c['id']
    bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.update()
    m=obj.data
    v=np.empty((len(m.vertices),3),np.float32)
    n=np.empty_like(v)
    m.vertices.foreach_get('co',v.ravel())
    m.vertices.foreach_get('normal',n.ravel())
    t=np.empty((len(m.loop_triangles),3),np.uint32)
    m.loop_triangles.foreach_get('vertices',t.ravel())
    # Blender (width, length, up) to glTF (length, up, width), metres
    mat=np.asarray(obj.matrix_world,np.float32)[[1,2,0],:3]
    if np.linalg.det(mat)<0:t=t[:,[0,2,1]]
    v=v@mat.T
    n=n@np.linalg.inv(mat)
    norm=np.linalg.norm(n,axis=1)
    n[norm<1e-7]=[0,1,0]
    n/=np.linalg.norm(n,axis=1,keepdims=True)
    dims=np.asarray(c['dims'])[[0,2,1]]/1000
    assert np.max(np.abs(np.ptp(v,axis=0)-dims))<.001
    v-=v.min(0)+np.ptp(v,axis=0)*[.5,0,.5]
    if material:
        sys.path.insert(0,str(here))
        from material_export import make_material
        return make_material(obj,v,n,t,out,c,packer)
    tmp=out/('raw-%s.glb'%os.getpid())
    tmp.write_bytes(raw_glb(v,n,t))
    target=out/(c['slot']+'.glb')
    try:
        args=['node',str(packer),'-i',str(tmp),'-o',str(target),'-c','-sp']
        if high:
            opts=['-vp','16','-vn','12']
            if len(t)>500000:opts+=['-si',str(500000/len(t)),'-sa']
            subprocess.run(args+opts,check=True)
        else:
            subprocess.run(args+['-si',str(min(1,65000/len(t))),'-se','0.003'],check=True)
        if not high and target.stat().st_size>1200000 and c['slot'] not in ('H10','H11'):
            subprocess.run(args+['-si',str(min(1,100000/len(t))),'-sa'],check=True)
    finally:
        tmp.unlink(missing_ok=True)
    b=target.read_bytes()
    d=json.loads(b[20:20+struct.unpack_from('<I',b,12)[0]])
    count=sum(d['accessors'][p['indices']]['count']//3 for mesh in d['meshes'] for p in mesh['primitives'])
    meta=dict(revision=1,slot=c['slot'],source=c['sha'],triangles=count,original=len(t),bytes=len(b),digest=hashlib.sha256(b).hexdigest())
    target.with_suffix('.json').write_text(json.dumps(meta))
    print('EXPORT',c['slot'],len(t),count,len(b),flush=True)

if slots[:1]==['--asset']:
    folder=root/'blender/vehicle-library'/slots[1]
    meta=json.loads((folder/'asset.json').read_bytes())
    m=meta['mesh']
    assert meta['id']==slots[1] and m['length_axis']=='Y'
    export(dict(id=meta['id'],name=m['name'],file=str(folder/m['file']),slot=meta['file_sha256'],
                sha=meta['file_sha256'],dims=[m[k+'_mm'] for k in ('length','width','height')]))
    cars=[]
for c in cars:
    if slots and c['slot'] not in slots:continue
    prior=out/(c['slot']+'.json')
    if prior.exists():
        record=json.loads(prior.read_bytes())
        if (material or high or record['bytes']<=1200000 or c['slot'] in ('H10','H11')) and record.get('revision',1)==1 and record['source']==c['sha'] and prior.with_suffix('.glb').exists() and hashlib.sha256(prior.with_suffix('.glb').read_bytes()).hexdigest()==record['digest']:continue
    export(c)
