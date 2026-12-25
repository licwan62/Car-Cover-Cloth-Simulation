import {RoomEnvironment} from 'three/addons/environments/RoomEnvironment.js';
import * as T from 'three';
import {OrbitControls} from 'three/addons/controls/OrbitControls.js';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
import {MeshoptDecoder} from 'three/addons/libs/meshopt_decoder.module.js';

const loader=new GLTFLoader().setMeshoptDecoder(MeshoptDecoder);
const palette=[0x65d9c8,0xffc57a,0x92bfff,0xf397bf];
const cache=new Map();
const local=new Map();
window.vehicleModel=(file,base64)=>local.get(file)?.(Uint8Array.from(atob(base64),ch=>ch.charCodeAt(0)).buffer);
function localFile(url,signal){
 return new Promise((resolve,reject)=>{
  const el=document.createElement('script');
  const finish=()=>{el.remove();local.delete(url);signal.removeEventListener('abort',cancel)};
  const cancel=()=>{finish();reject(new Error('Cancelled'))};
  signal.addEventListener('abort',cancel,{once:true});
  local.set(url,data=>{finish();resolve(data)});
  el.onerror=cancel;el.src='garbage-models/'+url+'.js';document.head.append(el);
 });
}
async function loadScene(url,signal){
 let bytes;
 if(location.protocol==='file:')bytes=await localFile(url,signal);
 else{
 const res=await fetch('models/'+url,{signal});
 if(!res.ok)throw Error('模型读取失败 '+res.status);
 bytes=await res.arrayBuffer();
 }
 signal.throwIfAborted();
 const model=await loader.parseAsync(bytes,'');
 model.scene.updateMatrixWorld(true);
 return model.scene;
}
async function getGeometry(car,signal){
 const url=car.glb;
 if(cache.has(url))return cache.get(url);
 const root=await loadScene(url,signal);
 const meshes=[];
 root.traverse(obj=>{if(obj.isMesh)meshes.push(obj)});
 if(meshes.length!==1)throw Error('模型结构有误');
 const mesh=meshes[0],g=mesh.geometry;
 // Expand quantized attributes to float before applying node transforms.
 for(const key of ['position','normal']){
  const a=g.getAttribute(key);
  const v=new Float32Array(a.count*3);
  for(let i=0;i<a.count;i++){
   v[3*i]=a.getX(i);v[3*i+1]=a.getY(i);v[3*i+2]=a.getZ(i);
  }
  g.setAttribute(key,new T.BufferAttribute(v,3));
 }
 g.applyMatrix4(mesh.matrixWorld);
 g.computeBoundingBox();
 const b=g.boundingBox,span=b.getSize(new T.Vector3()),center=b.getCenter(new T.Vector3());
 g.translate(-center.x,-b.min.y,-center.z);
 const [l,w,h]=car.dims;
 g.scale(l/1000/span.x,h/1000/span.y,w/1000/span.z);
 g.computeBoundingSphere();
 mesh.material.dispose();
 if(signal.aborted){g.dispose();throw new DOMException('Cancelled','AbortError')}
 cache.set(url,g);
 return g;
}

export function create(host,status,onState,comparisonColors=new Set()){
 const renderer=new T.WebGLRenderer({antialias:true,alpha:true,powerPreference:'low-power'});
 renderer.setPixelRatio(Math.min(devicePixelRatio,1.75));
 const scene=new T.Scene(),camera=new T.OrthographicCamera(-5,5,3,-3,.05,100);
 const canvas=renderer.domElement;
 canvas.setAttribute('aria-label','车辆三维对比，可拖动旋转，滚轮或双指缩放');
 host.append(canvas);
 const controls=new OrbitControls(camera,canvas);
 controls.enablePan=false;
 controls.maxPolarAngle=Math.PI/2;
 controls.minZoom=.55;controls.maxZoom=7;
 const group=new T.Group();
 const grid=new T.GridHelper(40,80,0x46617b,0x304861);
 grid.position.y=-.018;
 grid.material.transparent=true;grid.material.opacity=.48;
 scene.add(group,grid,new T.HemisphereLight(0xf1f7ff,0x566579,1.35));
 for(const [x,y,z,intensity] of [[-5,8,3,1.8],[3,3,-5,1.45]]){
  const sun=new T.DirectionalLight(0xffffff,intensity);
  sun.position.set(x,y,z);scene.add(sun);
 }
 let shadows=true,wire=false,ears=true;
 const overlay=document.createElement('canvas');
 overlay.className='ear-overlay';overlay.setAttribute('aria-hidden','true');host.append(overlay);
 const ctx=overlay.getContext('2d');
 let measures=[];
 function dimensions(w,h){
  const labels=[];
  const visible=items.filter(i=>i.mesh.visible);
  const targets=visible.length>1&&selected?visible.filter(i=>i.car.slot===selected):visible;
  for(const {mesh,car} of targets){
   const [l,b,z]=car.dims.map(v=>v/1000);
   const project=v=>{
    const p=new T.Vector3(...v).add(mesh.position).project(camera);
    return [(p.x+1)*w/2,(1-p.y)*h/2];
   };
   const center=project([0,z/2,0]),size=[l,z,b];
   for(const [idx,key,label,color] of [[0,0,'长','#80f1df'],[2,1,'宽','#ffca81'],[1,2,'高','#c0cfff']]){
    if(!measures[key])continue;
    const edges=[];
    for(const a of [-1,1])for(const b of [-1,1]){
     const v=[0,z/2,0];
     v[(idx+1)%3]+=a*size[(idx+1)%3]/2;v[(idx+2)%3]+=b*size[(idx+2)%3]/2;
     v[idx]-=size[idx]/2;const from=project(v);
     v[idx]+=size[idx];const to=project(v);
     const dx=to[0]-from[0],dy=to[1]-from[1],len=Math.hypot(dx,dy);
     if(len<3)continue;
     const nx=-dy/len,ny=dx/len;
     const side=(from[0]-center[0])*nx+(from[1]-center[1])*ny;
     edges.push({from,to,nx:nx*Math.sign(side),ny:ny*Math.sign(side),score:Math.abs(side)});
    }
    const text=label+' '+car.dims[key],half=ctx.measureText(text).width/2+5;
    let best;
    for(const edge of edges){
     const {from,to,nx,ny}=edge;
     const x=(from[0]+to[0])/2+nx*12,y=(from[1]+to[1])/2+ny*12;
     const penalty=(x<half+2||x>w-half-2||y<14||y>h-14||y<48&&Math.abs(x-w/2)<90?1000:0)+
      (labels.some(([u,v])=>Math.abs(x-u)<half*2&&Math.abs(y-v)<22)?2000:0);
     const score=edge.score-penalty;
     if(!best||score>best.score)best={...edge,x,y,score};
    }
    let x=best?.x??center[0],y=best?.y??center[1];
    if(best){
     const {from,to,nx,ny}=best;
     ctx.beginPath();ctx.strokeStyle=color;ctx.lineWidth=1.4;ctx.setLineDash([]);
     for(const p of [from,to]){ctx.moveTo(p[0]+nx*5,p[1]+ny*5);ctx.lineTo(p[0]+nx*17,p[1]+ny*17)}
     ctx.moveTo(from[0]+nx*12,from[1]+ny*12);ctx.lineTo(to[0]+nx*12,to[1]+ny*12);ctx.stroke();
    }
    x=Math.min(w-half-3,Math.max(half+3,x));y=Math.max(Math.abs(x-w/2)<88?47:12,Math.min(h-13,y));
    for(let j=0;j<10&&labels.some(([u,v])=>Math.abs(x-u)<half*2&&Math.abs(y-v)<22);j++)y=y+23<h-10?y+23:48;
    labels.push([x,y]);ctx.fillStyle='#0c2038ef';ctx.fillRect(x-half,y-10,half*2,20);ctx.fillStyle=color;ctx.fillText(text,x,y+4);
   }
  }
 }
 function markers(){
  const earVisible=ears&&view==='7';
  overlay.hidden=!earVisible&&!measures.some(Boolean);
  if(overlay.hidden)return;
  const w=host.clientWidth,h=host.clientHeight;
  overlay.width=w*2;overlay.height=h*2;ctx.scale(2,2);
  ctx.font='600 12px "Segoe UI",sans-serif';ctx.textAlign='center';
  if(measures.some(Boolean))dimensions(w,h);
  if(!earVisible)return;
  for(const {mesh,car} of items){
   if(!mesh.visible)continue;
   const r=car.shape,[l,width]=car.dims;
   function point(y,x){
    const v=new T.Vector3((y-l/2)/1000,0,(x-width/2)/1000).add(mesh.position).project(camera);
    return [(v.x+1)*w/2,(1-v.y)*h/2];
   }
   if(r.front){
    ctx.strokeStyle='#ffe173';ctx.lineWidth=2.5;ctx.lineJoin='round';ctx.setLineDash([]);
    for(const a of r.sides){
     ctx.beginPath();
     for(const [u,z] of a.path)ctx.lineTo(...point(z,u));
     ctx.stroke();
    }
    for(const side of r.sides){
     const v=point(side.front,side.root);
     ctx.fillStyle='#fff';ctx.beginPath();ctx.arc(...v,3.5,0,Math.PI*2);ctx.fill();
    }
   }
   const [x,y]=point(l*.61,width/2);
   const text=car.slot+(r.front?' 镜根弧长 '+r.arc+' mm':' 耳位待核');
   const size=ctx.measureText(text).width+12;
   if(size>w/items.filter(i=>i.mesh.visible).length&&axis==='Y'&&!focus)continue;
   const cx=Math.max(size/2,Math.min(w-size/2,x));
   ctx.fillStyle='rgba(10,26,43,.88)';ctx.fillRect(cx-size/2,y-12,size,23);
   ctx.fillStyle='#fff';ctx.fillText(text,cx,y+4);
  }
 }
 let extent=new T.Box3(),task,frame;
 function paint(){
  if(!frame)frame=requestAnimationFrame(()=>{frame=0;renderer.render(scene,camera);markers()});
 }
 function fit(){
  const w=host.clientWidth,h=host.clientHeight;
  if(!w||!h)return;
  renderer.setSize(w,h,false);
  const size=extent.getSize(new T.Vector3());
  const m=camera.matrixWorld.elements;
  const span=i=>Math.abs(m[i])*size.x+Math.abs(m[i+1])*size.y+Math.abs(m[i+2])*size.z;
  const half=Math.max(.1,.535*span(4),.55*span(0)*h/w);
  camera.top=half;camera.bottom=-half;camera.right=half*w/h;camera.left=-camera.right;
  camera.updateProjectionMatrix();paint();
 }
 const directions={9:[1,0,0],1:[-1,0,0],3:[0,0,1],7:[0,1,0]};
 const along={9:'Y',1:'Y',3:'X',7:'Z'};
 let axis='X',view='',selected='',focus='',items=[],alignment=0;
 let upgrade=null,issue='',progress='';
 let studio;
 function removePreview(item){
  if(!item.preview)return;
  const textures=new Set();
  item.preview.traverse(o=>{
   if(!o.isMesh)return;
   o.geometry.dispose();
   if(o.material.map)textures.add(o.material.map);
   o.material.dispose();
  });
  for(const map of textures){map.dispose();map.image?.close?.()}
  item.preview.removeFromParent();item.preview=null;
  item.mesh.material.visible=true;
 }
 async function materialPreview(all,initial=false){
  issue='';
  if(upgrade){upgrade.abort();upgrade=null;notify();return}
  const targets=initial?items.filter(i=>!comparisonColors.has(i.car.slot)):all?items:items.filter(i=>i.car.slot===selected);
  if(!targets.length)return;
  if(!initial&&targets.every(i=>i.preview)){
   targets.forEach(item=>{comparisonColors.add(item.car.slot);removePreview(item)});notify();return;
  }
  if(!initial)targets.forEach(item=>comparisonColors.delete(item.car.slot));
  const job=upgrade=new AbortController();
  const failed=[];
  try{
   for(const item of targets){
    if(item.preview)continue;
    progress='加载材质 · '+item.car.slot;notify();
    try{
     const root=await loadScene(item.car.material,job.signal);
     if(job.signal.aborted){removePreview({preview:root,mesh:{material:{}}});return}
     item.preview=root;
     if(!studio){
      const room=new RoomEnvironment(),pmrem=new T.PMREMGenerator(renderer);
      studio=pmrem.fromScene(room,.04);
      room.dispose();pmrem.dispose();
     }
     const bounds=new T.Box3().setFromObject(root,true),span=bounds.getSize(new T.Vector3()),center=bounds.getCenter(new T.Vector3());
     const [l,w,h]=item.car.dims;
     root.scale.set(l/1000/span.x,h/1000/span.y,w/1000/span.z);
     root.position.set(-center.x,-bounds.min.y,-center.z).multiply(root.scale);
     root.traverse(o=>{
      if(!o.isMesh)return;
      o.material.envMap=studio.texture;o.material.envMapIntensity=.52;
      o.material.wireframe=wire;o.material.needsUpdate=true;
     });
     item.mesh.add(root);item.mesh.material.visible=false;notify();
     await new Promise(resolve=>requestAnimationFrame(resolve));
     if(job.signal.aborted)return;
    }catch(e){
     if(job.signal.aborted)return;
     removePreview(item);failed.push(item.car.slot);
    }
   }
  }finally{
   if(upgrade===job){
    upgrade=null;issue=failed.length?failed.join('、')+' 材质未能加载，保留对比色':'';
    notify();
   }
  }
 }
 function state(){
  const high=items.filter(i=>i.high).map(i=>i.car.slot);
  onState({axis,view,selected,focus,high,preview:items.filter(i=>i.preview).map(i=>i.car.slot),busy:!!upgrade,count:items.length});
  return high;
 }
 function lower(item){
  removePreview(item);
  if(!item.high)return;
  const old=item.mesh.geometry;
  item.mesh.geometry=cache.get(item.car.glb);
  item.high=false;cache.delete(item.car.high);old.dispose();
 }
 async function quality(scope){
  issue='';
  if(upgrade){
   upgrade.abort();upgrade=null;
   if(scope==='low')items.forEach(lower);
   notify();return;
  }
  const targets=scope==='one'?items.filter(i=>i.car.slot===selected):items;
  if(!targets.length)return;
  const alreadyHigh=targets.every(i=>i.high);
  targets.forEach(item=>{comparisonColors.add(item.car.slot);removePreview(item)});
  if(scope==='all'&&alreadyHigh){notify();return}
  if(scope==='low'||alreadyHigh){
   targets.forEach(lower);notify();return;
  }
  const job=upgrade=new AbortController();
  progress='';
  const failed=[];
  try{
   for(const [index,item] of targets.entries()){
    if(item.high)continue;
    progress='加载高模 '+item.car.slot+' · '+(index+1)+' / '+targets.length;notify();
    try{
     const geometry=await getGeometry({...item.car,glb:item.car.high},job.signal);
     if(job.signal.aborted)return;
     item.mesh.geometry=geometry;item.high=true;notify();
     await new Promise(resolve=>requestAnimationFrame(resolve));
     if(job.signal.aborted)return;
    }catch(e){
     if(job.signal.aborted)return;
     failed.push(item.car.slot);
    }
   }
  }finally{
   if(upgrade===job){
    upgrade=null;
    issue=failed.length?failed.join('、')+' 高模加载失败，保留低模':'';
    notify();
   }
  }
 }
 function notify(){
  for(const {mesh,car} of items)mesh.material.emissive.setHex(!focus&&car.slot===selected?0x214b57:0);
  const high=state();
  paint();
  if(items.length)status.textContent=issue||(upgrade?progress:(focus?'聚焦 '+focus:selected?'已选 '+selected:'点选车辆')+(items.some(i=>i.preview&&(!selected||i.car.slot===selected))?' · 材质预览':selected?(high.includes(selected)?' · 高模':' · 低模'):high.length?' · 高模 '+high.length+'/'+items.length:'')+(view==='7'&&ears?' · 黄线至镜根 · 白点镜根':' · 双击聚焦')+(measures.some(Boolean)?' · mm':'')+' · 拖动旋转');
 }
 function frameCars(direction){
  if(!items.length)return;
  extent.makeEmpty();
  for(const {mesh,shadow,car} of items){
   mesh.visible=!focus||focus===car.slot;
   shadow.visible=shadows&&mesh.visible&&(axis!=='Z'||mesh.position.y===0);
   if(mesh.visible)extent.expandByObject(mesh);
  }
  const delta=direction?new T.Vector3(...direction):camera.position.clone().sub(controls.target);
  controls.target.copy(extent.getCenter(new T.Vector3()));
  camera.position.copy(controls.target).add(delta.normalize().multiplyScalar(30));
  camera.zoom=1;controls.update();camera.updateMatrixWorld();fit();notify();
 }
 function arrange(){
  const idx={X:1,Y:0,Z:2}[axis];
  const longest=Math.max(...items.map(({car})=>car.dims[0]));
  let edge=axis==='Z'?0:-items.reduce((total,{car})=>total+car.dims[idx]/1000+.55,0)/2+.275;
  for(const {mesh,shadow,car} of items){
   const span=car.dims[idx]/1000;
   const x=(car.dims[0]-longest)*(.5-alignment)/1000;
   mesh.position.set(axis==='Y'?edge+span/2:x,axis==='Z'?edge:0,axis==='X'?edge+span/2:0);
   shadow.position.copy(mesh.position);shadow.position.y-=.006;
   edge+=span+.55;
  }
 }
 function reset(){
  focus=selected='';freeView();
 }
 function freeView(){
  view='';
  frameCars(axis==='Z'?[-6,3,16]:axis==='Y'?[-3,8,16]:[-8,items.length>1?18:6,13]);
 }
 function isolate(slot){
  if(!slot){
   focus='';lastTap=null;
   if(along[view]===axis){axis=view==='3'?'Z':'X';arrange()}
   frameCars(directions[view]);return
  }
  if(!items.some(i=>i.car.slot===slot))return;
  focus=selected=slot;frameCars();
 }
 function command(key,preset){
  if(!items.length)return;
  if(key==='Home')return reset();
  if(key==='Free')return freeView();
  if(key==='.')return isolate(focus?'':selected||items[0].car.slot);
  if(preset&&!focus){axis=preset;arrange()}
  if(directions[key]){
   view=key;
   if(!focus&&items.length>1&&axis===along[key]){axis=key==='3'?'Z':'X';arrange()}
   frameCars(directions[key]);
  }else if(['X','Y','Z'].includes(key)){
   axis=key;focus='';arrange();
   view=axis==='X'?'1':'3';frameCars(directions[view]);
  }
 }
 const ray=new T.Raycaster(),pointer=new T.Vector2();
 let start,lastTap;
 canvas.tabIndex=0;
 canvas.addEventListener('pointerdown',e=>{
  canvas.focus({preventScroll:true});
  start=e.isPrimary&&e.button===0?[e.clientX,e.clientY]:null;
 });
 canvas.addEventListener('pointerup',e=>{
  if(!start||Math.hypot(e.clientX-start[0],e.clientY-start[1])>5)return;
  start=null;
  const r=canvas.getBoundingClientRect();
  pointer.set((e.clientX-r.left)/r.width*2-1,1-(e.clientY-r.top)/r.height*2);
  ray.setFromCamera(pointer,camera);
  const hit=ray.intersectObjects(items.map(i=>i.mesh).filter(m=>m.visible),false)[0];
  if(!hit){lastTap=null;if(!focus){selected='';notify()}return}
  selected=hit.object.userData.slot;
  const now=performance.now();
  if(!focus&&lastTap&&lastTap.slot===selected&&now-lastTap.time<420&&Math.hypot(e.clientX-lastTap.x,e.clientY-lastTap.y)<12){
   lastTap=null;isolate(selected);
  }else{lastTap={slot:selected,time:now,x:e.clientX,y:e.clientY};notify()}
 });
 let orbitStart;
 controls.addEventListener('start',()=>{orbitStart=camera.position.clone()});
 controls.addEventListener('end',()=>{if(view&&orbitStart&&camera.position.distanceTo(orbitStart)>.001){view='';notify()}});
 const observer=new ResizeObserver(fit);
 observer.observe(host);
 controls.addEventListener('change',paint);
 function clear(){
  upgrade?.abort();upgrade=null;issue='';
  task?.abort();items.forEach(removePreview);
  for(const mesh of group.children){
   mesh.material.dispose();
   if(mesh.userData.shadow)mesh.geometry.dispose();
  }
  group.clear();items=[];lastTap=null;
 }
 async function show(cars,align,initialAxis,initialView,initialFocus){
  clear();focus=selected=view='';axis=initialAxis;alignment=align;onState({axis,view:initialView,selected,focus});
  task=new AbortController();
  const {signal}=task;
  for(const [url,g] of cache)if(!cars.some(c=>c.glb===url||c.high===url)){cache.delete(url);g.dispose()}
  status.textContent=cars.length?'正在载入 3D 模型…':'请从车辆库选择车辆';
  paint();
  if(!cars.length)return;
  try{
   const shapes=await Promise.all(cars.map(c=>getGeometry(c,signal)));
   if(signal.aborted)return;
   for(const [i,c] of cars.entries()){
    const [l,w]=c.dims;
    const high=cache.has(c.high);
    const mesh=new T.Mesh(high?cache.get(c.high):shapes[i],new T.MeshStandardMaterial({color:palette[c.index],wireframe:wire,roughness:.57,metalness:.18,side:T.DoubleSide}));
    mesh.userData.slot=c.slot;
    mesh.geometry.computeBoundingBox();
    const shadow=new T.Mesh(new T.CircleGeometry(1,48),new T.MeshBasicMaterial({color:0x010813,transparent:true,opacity:.53,depthWrite:false}));
    shadow.rotation.x=-Math.PI/2;shadow.scale.set(l/1940,w/1950,1);
    shadow.position.copy(mesh.position);shadow.position.y=-.006;shadow.userData.shadow=true;
    group.add(mesh,shadow);items.push({mesh,shadow,car:c,high});
   }
   arrange();reset();
   if(initialFocus)isolate(initialFocus);
   if(initialView)command(initialView);
   await materialPreview(true,true);
  }catch(e){
   if(signal.aborted)return;
   task.abort();status.textContent='模型未能加载，请重试或切回二维视图';console.error(e);
  }
 }
 function display(options){
  measures=[options.length,options.width,options.height];
  ears=options.ear;grid.visible=options.grid;shadows=options.shadows;wire=options.wire;
  for(const {mesh,shadow,preview} of items){
   preview?.traverse(o=>{if(o.isMesh)o.material.wireframe=wire});
   mesh.material.wireframe=wire;
   shadow.visible=shadows&&mesh.visible&&(axis!=='Z'||mesh.position.y===0);
  }
  notify();
 }
 return {show,reset,command,isolate,display,quality,materialPreview,dispose(){
  clear();observer.disconnect();controls.dispose();cancelAnimationFrame(frame);
  for(const g of cache.values())g.dispose();
  cache.clear();grid.geometry.dispose();grid.material.dispose();studio?.dispose();renderer.dispose();canvas.remove();overlay.remove();
 }};
}
