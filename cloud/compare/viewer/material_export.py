"""Blender companion for export.py. Only embedded base colors and numeric PBR hints leave the library."""
import sys,os,io,struct,json,subprocess,hashlib
import numpy as np
sys.path.append(os.environ['VEHICLE_PIL'])
from PIL import Image

def make_material(obj,v,n,t,out,c,packer):
    m=obj.data
    uv=m.uv_layers.active
    uvdata=np.zeros((len(m.loops),2),np.float32)
    if uv:
        uv.data.foreach_get('uv',uvdata.ravel())
        uvdata[:,1]=1-uvdata[:,1]
        np.nan_to_num(uvdata,copy=False)
    ids=np.empty(len(t),np.int32)
    m.loop_triangles.foreach_get('material_index',ids)
    loops=np.empty_like(t)
    m.loop_triangles.foreach_get('loops',loops.ravel())
    if len(t) and m.loop_triangles[0].vertices[1]!=t[0,1]:loops=loops[:,[0,2,1]]
    binary=bytearray()
    views=[];acc=[];mats=[];prims=[];images=[];textures=[];seen={}
    def view(data):
        binary.extend(b'\0'*(-len(binary)%4))
        views.append(dict(buffer=0,byteOffset=len(binary),byteLength=len(data)))
        binary.extend(data)
        return len(views)-1
    def attribute(a,kind):
        x=dict(bufferView=view(a.tobytes()),componentType=5126,count=len(a),type='VEC2' if kind=='uv' else 'VEC3')
        if kind=='pos':x.update(min=a.min(0).tolist(),max=a.max(0).tolist())
        acc.append(x)
        return len(acc)-1
    def image_of(socket,depth=0):
        if depth>5:return
        for link in socket.links:
            node=link.from_node
            if node.type=='TEX_IMAGE':return node.image
            for child in node.inputs:
                if child.is_linked:
                    img=image_of(child,depth+1)
                    if img:return img
    def texture(img,limit):
        if not img or not img.packed_file or not uv:return
        if img.name in seen:return seen[img.name]
        try:
            src=Image.open(io.BytesIO(img.packed_file.data))
            src.thumbnail((limit,limit))
            data=io.BytesIO()
            src.convert('RGB').save(data,'JPEG',quality=84)
        except Exception:return
        images.append(dict(bufferView=view(data.getvalue()),mimeType='image/jpeg'))
        textures.append(dict(source=len(images)-1))
        seen[img.name]=len(textures)-1
        return seen[img.name]
    slots,counts=np.unique(ids,return_counts=True)
    for rank,idx in enumerate(slots[np.argsort(-counts)]):
        mat=obj.material_slots[int(idx)].material if idx<len(obj.material_slots) else None
        color=list(mat.diffuse_color) if mat else [.5,.5,.5,1]
        shader=next((x for x in mat.node_tree.nodes if x.type=='BSDF_PRINCIPLED'),None) if mat and mat.node_tree else None
        rough=.48;metal=.15;tex=None
        if shader:
            base=shader.inputs['Base Color']
            color=list(base.default_value)
            rough=shader.inputs['Roughness'].default_value
            metal=shader.inputs['Metallic'].default_value
            tex=texture(image_of(base),1024 if rank<2 else 512 if rank<7 else 256)
            if tex is not None:color=[1,1,1,1]
        if mat and any(key in mat.name.lower() for key in ('glass','windshield','windows')) and (tex is None or color[3]<.95):
            color=[.075,.14,.19,1];rough=.18;metal=.4
        pbr=dict(baseColorFactor=[min(1,max(0,a)) for a in color[:3]]+[1],roughnessFactor=max(.17,min(.95,rough)),metallicFactor=max(0,min(.85,metal)))
        faces=ids==idx
        verts=t[faces].ravel()
        attrs=dict(POSITION=attribute(v[verts],'pos'),NORMAL=attribute(n[verts],'normal'))
        if tex is not None:
            pbr['baseColorTexture']=dict(index=tex)
            attrs['TEXCOORD_0']=attribute(uvdata[loops[faces].ravel()],'uv')
        prims.append(dict(attributes=attrs,material=len(mats)))
        mats.append(dict(pbrMetallicRoughness=pbr,doubleSided=True))
    doc=dict(asset=dict(version='2.0'),scene=0,scenes=[dict(nodes=[0])],nodes=[dict(mesh=0)],meshes=[dict(primitives=prims)],materials=mats,accessors=acc,bufferViews=views,buffers=[dict(byteLength=len(binary))])
    if textures:doc.update(textures=textures,images=images)
    binary.extend(b'\0'*(-len(binary)%4))
    data=json.dumps(doc,separators=(',',':')).encode()
    data+=b' '*(-len(data)%4)
    target=out/(c['slot']+'.glb')
    tmp=out/('raw-%s.glb'%os.getpid())
    try:
        with tmp.open('wb') as f:
            f.write(struct.pack('<4sIIII',b'glTF',2,28+len(data)+len(binary),len(data),0x4e4f534a))
            f.write(data);f.write(struct.pack('<II',len(binary),0x004e4942));f.write(binary)
        del binary
        args=['node',str(packer),'-i',str(tmp),'-o',str(target),'-c','-sp','-vp','16']
        if len(t)>350000:args+=['-si',str(350000/len(t)),'-sa']
        subprocess.run(args,check=True)
    finally:tmp.unlink(missing_ok=True)
    b=target.read_bytes()
    desc=json.loads(b[20:20+struct.unpack_from('<I',b,12)[0]])
    count=sum(desc['accessors'][p['indices']]['count']//3 for mesh in desc['meshes'] for p in mesh['primitives'])
    meta=dict(slot=c['slot'],source=c['sha'],triangles=count,materials=len(desc.get('materials',[])),images=len(desc.get('images',[])),bytes=len(b),digest=hashlib.sha256(b).hexdigest())
    target.with_suffix('.json').write_text(json.dumps(meta))
    print('MAT',c['slot'],count,meta['materials'],meta['images'],len(b),flush=True)
