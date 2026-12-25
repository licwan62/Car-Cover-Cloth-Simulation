import {readFileSync} from 'node:fs';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
import {MeshoptDecoder} from 'three/addons/libs/meshopt_decoder.module.js';
import {Box3,Vector3} from 'three';
const [file,length,width]=process.argv.slice(2);
const bytes=readFileSync(file);
const gltf=await new GLTFLoader().setMeshoptDecoder(MeshoptDecoder).parseAsync(bytes.buffer.slice(bytes.byteOffset,bytes.byteOffset+bytes.byteLength),'');
const box=new Box3().setFromObject(gltf.scene,true),span=box.getSize(new Vector3());
const projections=[];
gltf.scene.traverse(m=>{
 if(!m.isMesh)return;
 const g=m.geometry,pos=g.attributes.position,v=new Vector3();
 const xyz=Array.from({length:pos.count},(_,i)=>{
  v.fromBufferAttribute(pos,i).applyMatrix4(m.matrixWorld).sub(box.min);
  return [v.x/span.x,v.z/span.z,v.y/span.y].map(n=>Math.round(n*1e6));
 });
 projections.push([xyz,Array.from(g.index.array)]);
});
console.log(JSON.stringify(projections));
