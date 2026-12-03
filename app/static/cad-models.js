import * as THREE from './vendor/three/three.module.js';
import {dxfSplinePaths} from './dxf-splines.js?v=1';

export function decodeCad(buffer,format,signal) {
  if(buffer.byteLength>40*1024*1024) throw new Error('模型交互预览限制为 40 MB，请先简化');
  return new Promise((resolve,reject)=>{
    const worker=format==='blend'?new Worker('/assets/blend-worker.js?v=1',{type:'module'}):new Worker('/assets/cad-worker.js?v=4');
    let timer;
    const finish=(error,result)=>{clearTimeout(timer);signal?.removeEventListener('abort',abort);worker.terminate();error?reject(error):resolve(result)};
    const abort=()=>finish(new Error('预览已关闭'));
    if(signal?.aborted) {abort();return;}
    signal?.addEventListener('abort',abort,{once:true});
    timer=setTimeout(()=>finish(new Error('模型解析超过 60 秒，请先简化文件')),60000);
    worker.onerror=()=>finish(new Error('模型解码器启动失败'));
    worker.onmessage=({data})=>finish(data.error?new Error(data.error):null,data.result);
    worker.postMessage(format==='blend'?buffer:{buffer,format},[buffer]);
  });
}

export async function parseCad(buffer,format,signal) {
  const result=await decodeCad(buffer,format,signal);
  if(result.dxf)return dxfModel(result.dxf);
  const group=new THREE.Group();
  if(format==='blend')group.userData.previewWarnings=['BLEND 基础网格预览；不执行脚本、修改器、动画和外部链接'];
  for(const item of result.meshes){
    const geometry=new THREE.BufferGeometry();geometry.setAttribute('position',new THREE.BufferAttribute(item.positions,3));
    if(item.normals)geometry.setAttribute('normal',new THREE.BufferAttribute(item.normals,3));
    geometry.setIndex(new THREE.BufferAttribute(item.indices,1));
    const material=new THREE.MeshStandardMaterial({color:new THREE.Color(...(item.color||[.56,.66,.8])),side:THREE.DoubleSide,
      transparent:item.opacity!=null&&item.opacity<1,opacity:item.opacity??1});
    const materials=[material];
    if(item.faces?.length){
      for(const face of item.faces){let index=0;if(face.color){index=materials.length;const m=material.clone();m.color.setRGB(...face.color);materials.push(m);}
        geometry.addGroup(face.first*3,(face.last-face.first+1)*3,index);}
    }
    const mesh=new THREE.Mesh(geometry,item.faces?.length?materials:material);mesh.name=item.name||'';
    if(item.matrix){mesh.matrix.fromArray(item.matrix);mesh.matrixAutoUpdate=false;}
    group.add(mesh);
  }
  return group;
}

function dxfModel(data) {
  const group=new THREE.Group(),warnings=new Set();let total=0,entities=0,labels=0;
  const vec=p=>new THREE.Vector3(Number(p?.x||0),Number(p?.y||0),Number(p?.z||0));
  const color=e=>{let c=e.color??data.tables?.layer?.layers?.[e.layer]?.color??0xb8cdf0;return c===0?0xb8cdf0:c};
  const line=(points,e,parent,closed=false)=>{
    total+=points.length;if(total>2000000)throw new Error('DXF 超过 200 万顶点');
    const geometry=new THREE.BufferGeometry().setFromPoints(points),material=new THREE.LineBasicMaterial({color:color(e)});
    parent.add(closed?new THREE.LineLoop(geometry,material):new THREE.Line(geometry,material));
  };
  const ocs=e=>{
    const normal=vec(e.extrusionDirection||e.normalVector||{z:1}).normalize();
    if(!normal.lengthSq())return new THREE.Matrix4();
    const x=(Math.abs(normal.x)<1/64&&Math.abs(normal.y)<1/64?new THREE.Vector3(0,1,0):new THREE.Vector3(0,0,1)).cross(normal).normalize();
    return new THREE.Matrix4().makeBasis(x,new THREE.Vector3().crossVectors(normal,x),normal);
  };
  const text=(e,parent)=>{
    if(++labels>200){warnings.add('文字超过 200 项，后续文字未显示');return;}
    const value=String(e.text||'').replace(/\\P/g,'\n').replace(/\\[A-Za-z][^;]*;/g,'').replace(/[{}]/g,'').slice(0,2000);
    if(!value.trim())return;
    const rows=value.split('\n').slice(0,30),canvas=document.createElement('canvas'),ctx=canvas.getContext('2d');ctx.font='48px sans-serif';
    canvas.width=Math.min(4096,Math.ceil(Math.max(...rows.map(r=>ctx.measureText(r).width)))+12);canvas.height=rows.length*60;
    ctx.font='48px sans-serif';ctx.textBaseline='top';ctx.fillStyle='#'+new THREE.Color(color(e)).getHexString();rows.forEach((r,i)=>ctx.fillText(r,6,i*60));
    const sprite=new THREE.Sprite(new THREE.SpriteMaterial({map:new THREE.CanvasTexture(canvas),depthTest:false}));
    const h=Math.max(.0001,e.textHeight||e.height||1);sprite.scale.set(h*canvas.width/48,h*canvas.height/48,1);sprite.center.set(0,1);
    sprite.position.copy(vec(e.startPoint||e.position));parent.add(sprite);
  };
  const add=(items,parent,depth=0,chain=[])=>{
    if(depth>12)throw new Error('DXF 块嵌套过深');
    for(const e of items||[]){
      if(++entities>100000)throw new Error('DXF 图元过多');
      if(e.visible===false||data.tables?.layer?.layers?.[e.layer]?.visible===false)continue;
      if(e.type==='INSERT'){
        if(chain.includes(e.name))throw new Error('DXF 块包含循环引用');
        const block=data.blocks?.[e.name];if(!block){warnings.add('未找到块 '+e.name);continue;}
        const g=new THREE.Group();g.position.copy(vec(e.position));g.rotation.z=(e.rotation||0)*Math.PI/180;g.scale.set(e.xScale??1,e.yScale??1,e.zScale??1);
        const content=new THREE.Group();content.position.copy(vec(block.position)).negate();g.add(content);parent.add(g);add(block.entities,content,depth+1,[...chain,e.name]);continue;
      }
      if(['TEXT','MTEXT'].includes(e.type)){text(e,parent);continue;}
      if (e.type==='HATCH') {
        if (e.hatchWarning) {warnings.add(e.hatchWarning);continue;}
        const hatch = e.hatchGeometry;
        if (!hatch) continue;
        const transform = ocs(e), z = e.elevation || 0;
        for (const key of ['vertices','segments','dots']) {
          const xy = hatch[key];
          if (!xy?.length) continue;
          total += xy.length/2;
          if (total>2000000) throw new Error('DXF 超过 200 万顶点');
          const positions = new Float32Array(xy.length/2*3), v = new THREE.Vector3();
          for (let i=0; i<xy.length; i+=2) v.set(xy[i],xy[i+1],z).applyMatrix4(transform).toArray(positions,i/2*3);
          const geometry = new THREE.BufferGeometry();
          geometry.setAttribute('position',new THREE.BufferAttribute(positions,3));
          if (key==='vertices') {
            geometry.setIndex(new THREE.BufferAttribute(hatch.indices,1));
            parent.add(new THREE.Mesh(geometry,new THREE.MeshBasicMaterial({color:color(e),side:THREE.DoubleSide,
              polygonOffset:true,polygonOffsetFactor:1,polygonOffsetUnits:1})));
          } else if (key==='segments') {
            parent.add(new THREE.LineSegments(geometry,new THREE.LineBasicMaterial({color:color(e)})));
          } else {
            parent.add(new THREE.Points(geometry,new THREE.PointsMaterial({color:color(e),size:2,sizeAttenuation:false})));
          }
        }
        continue;
      }
      if(e.type==='POINT'){const g=new THREE.BufferGeometry().setFromPoints([vec(e.position)]);parent.add(new THREE.Points(g,new THREE.PointsMaterial({color:color(e),size:3,sizeAttenuation:false})));continue;}
      if(['3DFACE','SOLID'].includes(e.type)){
        const v=e.vertices||[];if(v.length<3)continue;const order=e.type==='SOLID'?[0,1,3,0,3,2]:[0,1,2,0,2,3];const g=new THREE.BufferGeometry().setFromPoints(order.filter(i=>i<v.length).map(i=>vec(v[i])));g.computeVertexNormals();parent.add(new THREE.Mesh(g,new THREE.MeshStandardMaterial({color:color(e),side:THREE.DoubleSide})));continue;
      }
      let points=[],closed=false;
      if(e.type==='LINE')points=(e.vertices||[]).map(vec);
      else if(['POLYLINE','LWPOLYLINE'].includes(e.type)){
        const v=e.vertices||[];closed=!!e.shape;
        for(let i=0;i<v.length;i++){
          const a=v[i],b=v[(i+1)%v.length];points.push(vec(a));
          if(!a.bulge||(!closed&&i===v.length-1))continue;
          const dx=b.x-a.x,dy=b.y-a.y,k=(1-a.bulge*a.bulge)/(4*a.bulge),cx=(a.x+b.x)/2-dy*k,cy=(a.y+b.y)/2+dx*k;
          const radius=Math.hypot(a.x-cx,a.y-cy),theta=4*Math.atan(a.bulge),start=Math.atan2(a.y-cy,a.x-cx),steps=Math.max(2,Math.ceil(Math.abs(theta)*24));
          for(let j=1;j<steps;j++){const angle=start+theta*j/steps;points.push(new THREE.Vector3(cx+radius*Math.cos(angle),cy+radius*Math.sin(angle),a.z||e.elevation||0));}
        }
        if(e.type==='LWPOLYLINE')points=points.map(p=>p.applyMatrix4(ocs(e)));
      }else if(['ARC','CIRCLE'].includes(e.type)){
        let start=e.startAngle||0,end=e.type==='CIRCLE'?start+Math.PI*2:e.endAngle;
        while(end<start)end+=Math.PI*2;
        const steps=Math.max(8,Math.ceil((end-start)*32)),center=vec(e.center),matrix=ocs(e);
        for(let i=0;i<=steps;i++){const a=start+(end-start)*i/steps;points.push(new THREE.Vector3(center.x+e.radius*Math.cos(a),center.y+e.radius*Math.sin(a),center.z).applyMatrix4(matrix));}
      }else if(e.type==='ELLIPSE'){
        const center=vec(e.center),major=vec(e.majorAxisEndPoint),normal=vec(e.normalVector||{z:1}),minor=new THREE.Vector3().crossVectors(normal,major).normalize().multiplyScalar(major.length()*e.axisRatio);
        let start=e.startAngle||0,end=e.endAngle??Math.PI*2;while(end<start)end+=Math.PI*2;
        for(let i=0;i<=128;i++){const a=start+(end-start)*i/128;points.push(center.clone().addScaledVector(major,Math.cos(a)).addScaledVector(minor,Math.sin(a)));}
      }else if(e.type==='SPLINE'){
        let paths;
        try { paths = dxfSplinePaths(e); }
        catch (error) { warnings.add(error.message); continue; }
        for (const path of paths) line(path,e,parent);
        continue;
      }else{warnings.add(e.type+' 暂未绘制');continue;}
      if(points.length)line(points,e,parent,closed);
    }
  };
  add(data.entities,group);
  if (warnings.size) {
    let hasGeometry = false;
    group.traverse(object => { if (object.geometry) hasGeometry = true; });
    if (!hasGeometry) throw new Error([...warnings].join('；'));
  }
  group.userData.previewWarnings=[...warnings];return group;
}
