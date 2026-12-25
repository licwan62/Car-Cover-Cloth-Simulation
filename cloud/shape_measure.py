"""Plan-view only. Measure transverse distances on a 2D silhouette, never fabric length."""
from pathlib import Path
import json,os,shutil,subprocess
import numpy as np
from scipy import ndimage as ndi,signal

ROOT=Path(__file__).resolve().parent.parent
PARK=ROOT/'output/parking'
OUT=PARK/'geometry'
VERSION='mirror-root-v5'
STEP=4

def silhouette(paths,L,W):
    # TOP polygons are [transverse, longitudinal] in millimetres.
    y=np.arange(0,L,STEP)+.5
    low=np.full(len(y),np.inf)
    high=np.full(len(y),-np.inf)
    for path in paths:
        for (x1,y1),(x2,y2) in zip(path,path[1:]+path[:1]):
            if y1==y2:continue
            idx=slice(*np.searchsorted(y,sorted([y1,y2])))
            x=x1+(y[idx]-y1)*(x2-x1)/(y2-y1)
            low[idx]=np.minimum(low[idx],x)
            high[idx]=np.maximum(high[idx],x)
    valid=(high>low)&(low>=-5)&(high<=W+5)
    if valid.mean()<.95:return None
    return [np.interp(y,y[valid],x[valid]) for x in [low,high]]

def estimate(edges):
    if edges is None:return {'reason':'轮廓不连续'}
    a,b=[ndi.median_filter(x,3) for x in edges]
    width=b-a
    body=ndi.grey_opening(width,size=111)
    peak=float(body.max())
    if peak<=0:return {'reason':'无有效轮廓'}
    center=int(round(np.median((a+b)[len(a)//5:-len(a)//5])*.5))
    ratio=lambda f:round(float(body[round(f*(len(body)-1))])*100/peak,1)
    result=dict(center=center,body_width=round(peak),nose_pct=ratio(.05),tail_pct=ratio(.95),
                fill_pct=round(100*float(body.mean())/peak,1),
                outline=[[i*STEP,round(float(a[i])),round(float(b[i]))] for i in range(0,len(a),3)])
    peaks,stats=signal.find_peaks(width,prominence=90,width=(7,96),wlen=209)
    pairs=[]
    for i,pos in enumerate(peaks):
        if not .18<=pos/len(a)<=.61 or width[pos]<.85*peak:continue
        # Bound both shoulders locally to avoid mistaking a broad fender for a mirror.
        if width[pos]-max(width[pos-85:pos-42].min(),width[pos+42:pos+85].min())<90:continue
        start=max(0,pos-104)
        local=width[start:pos+105]
        j=pos-start
        baseline=max(min(local[:j]),min(local[j+1:]))
        if (width[pos]-baseline)<90:continue
        mask=local>baseline+(width[pos]-baseline)*.18
        labels,_=ndi.label(mask)
        region=np.flatnonzero(labels==labels[j])+start
        if not 48<=len(region)*STEP<=415:continue
        refs=np.r_[region[0]-55:region[0]-16,region[-1]+16:region[-1]+55]
        if min(refs)<0 or max(refs)>=len(a):continue
        sides=[]
        for edge,sgn in [(a,-1),(b,1)]:
            door=np.interp(region,[refs[19],refs[-20]],[np.median(edge[refs[:39]]),np.median(edge[refs[-39:]])])
            protrusion=sgn*(edge[region]-door)
            if not 40<=max(protrusion)<=505:break
            weights=np.maximum(0,protrusion-12)
            front=round(float(np.average(region,weights=weights))*STEP)
            root=round(float(np.average(door,weights=weights)))
            tip=round(float(edge[region[np.argmax(protrusion)]]))
            lateral=abs(tip-center)
            sides.append(dict(front=front,tip=tip,root=root,outer=lateral,base=abs(root-center),
                              reach=abs(tip-root),offset=abs(root-center)))
        if len(sides)!=2 or abs(sides[0]['front']-sides[1]['front'])>80 or abs(sides[0]['reach']-sides[1]['reach'])>110:continue
        for side in sides:
            side['cut']=[int(region[0]-12)*STEP,int(region[-1]+12)*STEP]
        pairs.append(sides)
    if len(pairs)!=1:
        return dict(result,reason='未找到唯一成对外凸' if not pairs else '多处外凸待核')
    result['sides']=pairs[0]
    for key in ['front','offset','outer','base','reach']:
        result[key]=round(sum(s[key] for s in pairs[0])/2)
    return result

def lightweight(m):
    # New arrivals use the same GLB converter as the web viewer, then keep only the XZ projection.
    folder=ROOT/'blender/vehicle-library'/m['id']
    asset=json.loads((folder/'asset.json').read_bytes())
    assert asset['file_sha256']==m['file_sha256'] and asset['mesh']['length_axis']=='Y'
    viewer=ROOT/'cloud/compare/viewer'
    exe=os.getenv('BLENDER_EXE') or shutil.which('blender') or r'C:\Program Files\Blender Foundation\Blender 5.2\blender.exe'
    target=PARK/'web3d'/(m['file_sha256']+'.glb')
    if not target.exists():
        subprocess.run([exe,'-b','--factory-startup','--disable-autoexec','--python-exit-code','1','-P',str(viewer/'export.py'),'--','--asset',m['id']],check=True)
    import cv2
    meshes=json.loads(subprocess.check_output(['node',str(viewer/'outline.mjs'),str(target)]))
    dims=np.array([m[k+'_mm'] for k in ['length','width','height']])
    profiles={}
    for view,axes in [('TOP',[1,0])]:
        size=dims[axes]
        raster=np.zeros(tuple(np.ceil(size[::-1]/STEP).astype(int)+1),np.uint8)
        for pts,indices in meshes:
            coords=np.rint(np.array(pts)[:,axes]*size/(1e6*STEP)).astype(np.int32)
            for tri in coords[np.reshape(indices,(-1,3))]:
                cv2.fillConvexPoly(raster,tri,1)
        contours,_=cv2.findContours(raster,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
        profiles[view]=[np.minimum(size,cv2.approxPolyDP(path,1,True)[:,0]*STEP).tolist() for path in contours if cv2.contourArea(path)>0]
    return profiles

def nose_arcs(paths,row):
    # Coordinates are transverse and longitudinal millimetres, nose first.
    from shapely import Polygon,LineString,Point,get_parts,box
    from shapely.ops import substring
    poly=max((p for path in paths if len(path)>2 for p in get_parts(Polygon(path).buffer(0))),key=lambda p:p.area)
    coords=lambda ring:[[round(a,2),round(b,2)] for a,b in ring.coords]
    data={'outline':coords(poly.exterior)}
    if not row.get('sides'):return data
    sides=row['sides']
    left,right=sides[0]['cut']
    center=row['center']
    def end_path(a,b,y):
        part=max(get_parts(poly.intersection(box(-100,a,20000,b))),key=lambda q:q.area)
        ring=LineString(part.exterior.coords)
        cross=part.intersection(LineString([(-100,y),(20000,y)]))
        pts=[Point(x,y) for x in (cross.bounds[0],cross.bounds[2])]
        i,j=map(ring.project,pts)
        if i>j:
            ring=ring.reverse()
            i,j=map(ring.project,pts)
        direct=substring(ring,i,j)
        if direct.length>ring.length/2:return list(direct.coords)
        return list(substring(ring,i,0).coords)+list(substring(ring,ring.length,j).coords)
    nose=end_path(-100,left,left)
    tail=end_path(right,20000,right)
    roots=[(s['root'],s['front']) for s in sides]
    body=Polygon(nose+[roots[1]]+tail[::-1]+[roots[0]]).buffer(0)
    body=max(get_parts(body),key=lambda p:p.area)
    arc=LineString(nose)
    start=Point(center,arc.intersection(LineString([(center,-100),(center,left)])).bounds[1])
    first=arc.project(start)
    for i,s in enumerate(sides):
        line=LineString(list(substring(arc,first,arc.length if i else 0).coords)+[roots[i]])
        s['path']=coords(line)
        s['arc']=round(line.length)
    data['arc']=round(sum(s['arc'] for s in sides)/2)
    data['body']=coords(body.exterior)
    data['body_pct']=round(100*body.exterior.length/body.minimum_rotated_rectangle.length,2)
    return data

def collect(models, *, tolerate_errors=False):
    OUT.mkdir(parents=True,exist_ok=True)
    plan={c['sha']:c for c in json.loads((PARK/'plan.json').read_bytes())['cars']}
    output={}
    for mid,m in models.items():
        key=m['file_sha256']
        cache=OUT/(key+'-'+VERSION+'.json')
        try:
            if not cache.exists():
                c=plan.get(key)
                source=PARK/'fast/profiles'/((c['slot'] if c else '')+'.json')
                if c and source.exists():
                    profiles=json.loads(source.read_bytes())
                    method='俯视轮廓'
                else:
                    profiles=lightweight(m)
                    method='轻量 GLB 俯视投影'
                row=estimate(silhouette(profiles['TOP'],m['length_mm'],m['width_mm']))
                row.pop('outline',None)
                row.update(nose_arcs(profiles['TOP'],row))
                cache.write_text(json.dumps(dict(file=key,version=VERSION,method=method,**row),ensure_ascii=False,separators=(',',':')),encoding='utf8')
            output[mid]=json.loads(cache.read_bytes())
        except Exception:
            if not tolerate_errors:raise
            import traceback
            traceback.print_exc()
            output[mid]=dict(file=key,version=VERSION,reason='轮廓生成失败，待重新同步')
    return output

if __name__=='__main__':
    models=json.loads((ROOT/'output/fit-release/bundle/assets.json').read_bytes())['models']
    rows=collect(models)
    cars=json.loads((PARK/'plan.json').read_bytes())['cars']
    mapping={c['id']:{'slot':c['slot'],'file':c['sha'],'size':c['size']} for c in cars}
    (OUT/'slots.json').write_text(json.dumps(mapping,ensure_ascii=False),encoding='utf8')
    (OUT/'measurements.json').write_text(json.dumps(rows,ensure_ascii=False,separators=(',',':')),encoding='utf8')
    for c in cars:
        r=rows[c['id']]
        print(c['slot'],r.get('reason','OK'),*[r.get(k) for k in ('front','offset','arc','body_pct')])

