import {parseBlend,extractMeshes,extractObjects} from './vendor/blend/jsblender.js';
import {Decompress} from './vendor/blend/fzstd.js';

const LIMIT=160*1024*1024;
async function unpack(buffer) {
  const input=new Uint8Array(buffer),parts=[];let size=0;
  const append=chunk=>{size+=chunk.length;if(size>LIMIT)throw new Error('BLEND 解压内容超过 160 MB');parts.push(chunk.slice())};
  if(input[0]===0x28&&input[1]===0xb5){new Decompress(append).push(input,true);}
  else if(input[0]===0x1f&&input[1]===0x8b){
    const reader=new Blob([input]).stream().pipeThrough(new DecompressionStream('gzip')).getReader();
    try {while(true){const {done,value}=await reader.read();if(done)break;append(value);}}
    finally {await reader.cancel();}
  } else return input;
  const bytes=new Uint8Array(size);let offset=0;for(const part of parts){bytes.set(part,offset);offset+=part.length;}return bytes;
}

function legacyMeshes(data) {
  const r=data.reader,layout=r.layoutOf('Mesh'),id=r.layoutOf('ID'),meshes=[];
  const field=(l,...names)=>names.map(n=>l.fieldByName.get(n)).find(Boolean);
  const number=(base,...names)=>{const f=field(layout,...names);return f?r.readInt32(base+f.offset):0};
  const ptr=(base,l,...names)=>{const f=field(l,...names);return f?r.blockAt(r.readPointer(base+f.offset),base):null};
  const layers=(base,...names)=>{
    const f=field(layout,...names);if(!f)return[];
    const c=r.layoutOf('CustomData'),cl=r.layoutOf('CustomDataLayer'),at=base+f.offset;
    const count=r.readInt32(at+field(c,'totlayer').offset),block=ptr(at,c,'layers');
    if(count<0||count>1000)throw new Error('BLEND 属性数量无效');
    if(!block)return[];
    if(count*cl.size>block.size)throw new Error('BLEND 属性区不完整');
    const result=[];
    for(let i=0;i<count;i++){
      const at=block.dataOffset+i*cl.size;
      result.push({name:r.readCString(at+field(cl,'name').offset,64),type:r.readInt32(at+field(cl,'type').offset),block:ptr(at,cl,'data')});
    }return result;
  };
  for(const block of data.blocks.filter(b=>b.code==='ME')){
    const base=block.dataOffset,n=number(base,'totvert','verts_num'),faces=number(base,'totpoly','faces_num'),loops=number(base,'totloop','corners_num');
    if(n<0||faces<0||loops<0||n>2000000||faces>2000000||loops>6000000)throw new Error('BLEND 网格超过预览限制');
    const vs=layers(base,'vdata','vert_data'),ls=layers(base,'ldata','corner_data'),ps=layers(base,'pdata','face_data');
    const positions=new Float32Array(n*3),corners=new Uint32Array(loops);
    const vp=vs.find(x=>x.name==='position')?.block;
    if(vp)positions.set(r.readFloatArray(vp.dataOffset,n*3));
    else {
      const vertices=ptr(base,layout,'mvert')||vs.find(x=>x.type===0)?.block;
      if(!vertices)continue;const vl=r.layoutOf('MVert'),co=field(vl,'co').offset;
      for(let i=0;i<n;i++)positions.set(r.readFloatArray(vertices.dataOffset+i*vl.size+co,3),i*3);
    }
    const cp=ls.find(x=>x.name==='.corner_vert')?.block;
    if(cp)corners.set(r.readInt32Array(cp.dataOffset,loops));
    else {
      const vertices=ptr(base,layout,'mloop')||ls.find(x=>x.type===26)?.block;
      if(!vertices)continue;const ll=r.layoutOf('MLoop');
      for(let i=0;i<loops;i++)corners[i]=r.readUint32(vertices.dataOffset+i*ll.size+field(ll,'v').offset);
    }
    let offsets;const fp=ptr(base,layout,'poly_offset_indices','face_offset_indices');
    if(fp)offsets=r.readInt32Array(fp.dataOffset,faces+1);
    else {
      const polys=ptr(base,layout,'mpoly')||ps.find(x=>x.type===25)?.block;
      if(!polys)continue;const pl=r.layoutOf('MPoly');offsets=new Int32Array(faces+1);
      for(let i=0;i<faces;i++){const at=polys.dataOffset+i*pl.size;offsets[i]=r.readInt32(at+field(pl,'loopstart').offset);offsets[i+1]=offsets[i]+r.readInt32(at+field(pl,'totloop').offset);}
    }
    const triangles=[];
    for(let i=0;i<faces;i++){
      const start=offsets[i],end=offsets[i+1];
      if(start<0||end<start||end>loops)throw new Error('BLEND 面索引无效');
      for(let j=start+1;j+1<end;j++)triangles.push(corners[start],corners[j],corners[j+1]);
    }
    const name=r.readCString(base+field(layout,'id').offset+field(id,'name').offset,66).slice(2);
    meshes.push({name,vertices:positions,triangles:new Uint32Array(triangles)});
  }return meshes;
}

self.onmessage=async({data:buffer})=>{
  try{
    const data=parseBlend(await unpack(buffer)),r=data.reader,layout=r.layoutOf('Mesh');let total=0;
    for(const block of data.blocks.filter(b=>b.code==='ME')){
      for(const names of [['totvert','verts_num'],['totloop','corners_num'],['totpoly','faces_num']]){
        const f=names.map(n=>layout.fieldByName.get(n)).find(Boolean);if(!f)continue;
        const n=r.readInt32(block.dataOffset+f.offset);
        if(n<0||n>6000000)throw new Error('BLEND 网格规模无效');
        if(names[0]==='totvert')total+=n;
      }
    }
    if(total>2000000)throw new Error('BLEND 超过 200 万顶点');
    const meshes=layout.fieldByName.has('attribute_storage')?extractMeshes(data):legacyMeshes(data);
    const byName=new Map(meshes.map(m=>[m.name,m]));
    const result=[];let vertices=0;
    for(const object of extractObjects(data).filter(o=>o.type===1)){
      const mesh=byName.get(object.dataName);if(!mesh?.triangles.length)continue;
      vertices+=mesh.vertices.length/3;if(vertices>2000000)throw new Error('BLEND 场景超过 200 万顶点');
      for(const index of mesh.triangles)if(index>=mesh.vertices.length/3)throw new Error('BLEND 网格索引无效');
      result.push({name:object.name,positions:mesh.vertices,indices:mesh.triangles,matrix:Array.from(object.worldMatrix)});
    }
    if(!result.length)throw new Error('BLEND 中没有可读取的基础网格');
    const transfer=[...new Set(result.flatMap(m=>[m.positions.buffer,m.indices.buffer]))];
    self.postMessage({result:{meshes:result}},transfer);
  }catch(error){self.postMessage({error:error?.message||String(error)});}
};
