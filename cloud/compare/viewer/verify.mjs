import {readFileSync,writeFileSync} from 'node:fs';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
import {MeshoptDecoder} from 'three/addons/libs/meshopt_decoder.module.js';
import {Box3,Vector3} from 'three';
import validator from 'gltf-validator';
const high=process.argv.includes('--high');
const out=new URL('../../../output/parking/'+(high?'web3d-high':'web3d')+'/',import.meta.url);
const load=name=>readFileSync(new URL(name,out));
const cars=JSON.parse(load('../plan.json')).cars;
const loader=new GLTFLoader().setMeshoptDecoder(MeshoptDecoder);
const results=[];
for(const {slot,dims} of cars){
 const file=load(slot+'.glb');
 const check=await validator.validateBytes(new Uint8Array(file),{maxIssues:10});
 if(check.issues.numErrors)throw Error(slot+JSON.stringify(check.issues.messages.slice(0,3)));
 const model=await loader.parseAsync(file.buffer.slice(file.byteOffset,file.byteOffset+file.byteLength),'');
 const bounds=new Box3().setFromObject(model.scene,true);
 const size=bounds.getSize(new Vector3()).multiplyScalar(1000);
 const diff=[size.x,size.z,size.y].map((v,i)=>Math.round(v-dims[i]));
 if(!diff.every(Number.isFinite))throw Error(slot);
 results.push({slot,diff,max:Math.max(...diff.map(Math.abs)),warnings:check.issues.numWarnings});
}
writeFileSync(new URL(high?'../release/high-verified.json':'../release/verified.json',out),JSON.stringify(results));
console.log(results.length,results.sort((a,b)=>b.max-a.max).slice(0,6));
