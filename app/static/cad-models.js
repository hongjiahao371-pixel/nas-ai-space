import * as THREE from './vendor/three/three.module.js';
import {makeCadLabels} from './cad-annotations.js?v=2';
import {dxfSplinePaths} from './dxf-splines.js?v=1';

export function decodeCad(buffer,format,signal) {
  if(buffer.byteLength>40*1024*1024) throw new Error('模型交互预览限制为 40 MB，请先简化');
  return new Promise((resolve,reject)=>{
    const worker=format==='blend'?new Worker('/assets/blend-worker.js?v=1',{type:'module'}):new Worker('/assets/cad-worker.js?v=6');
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
  if(result.dxf)return buildDxfDrawing(result.dxf);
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

export function buildDxfDrawing(data) {
  const group=new THREE.Group(),warnings=new Set();let total=0,entities=0,labels=0;
  const cadLabel=makeCadLabels();
  const legacyTxtStyles=new Set(data.legacyTxtStyles||[]);
  const blocks=new Map(Object.entries(data.blocks||{}).map(([name,block])=>[name.toUpperCase(),block]));
  const layers=new Map(Object.entries(data.tables?.layer?.layers||{}).map(([name,layer])=>[name.toUpperCase(),layer]));
  const vec=p=>new THREE.Vector3(Number(p?.x||0),Number(p?.y||0),Number(p?.z||0));
  const color=e=>e.previewColor ?? 0xb8cdf0;
  const countVertices=count=>{
    total+=count;
    if(total>2000000)throw new Error('DXF 超过 200 万顶点');
  };
  const line=(points,e,parent,closed=false)=>{
    countVertices(points.length);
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
  const add=(items,parent,chain=[],context={})=>{
    for(const original of items||[]){
      if(++entities>100000)throw new Error('DXF 图元过多');
      const layerName=String(original.layer||'0').toUpperCase();
      const layer=layers.get(layerName==='0' && context.layer ? context.layer : layerName);
      if(original.visible===false || layer?.visible===false || layer?.frozen)continue;
      if(context.dimension && original.type==='POINT' && layerName==='DEFPOINTS')continue;
      const explicit=original.colorIndex===0 && original.color===0 ? undefined : original.color;
      const inherited=original.colorIndex===0 ? context.color : undefined;
      const e={...original,previewColor:explicit ?? inherited ?? layer?.color ?? 0xb8cdf0};
      if(e.type==='INSERT' || e.type==='DIMENSION'){
        const dimension=e.type==='DIMENSION', name=String((dimension?e.block:e.name)||'');
        const key=name.toUpperCase(), block=blocks.get(key), attributes=e.attributes||[];
        if(!block || (dimension && !block.entities?.length)){
          warnings.add(dimension?'尺寸标注缺少内嵌绘图块':'未找到块 '+name);
          if (!attributes.length) continue;
        }
        if(chain.includes(key) || chain.length>=12){
          warnings.add(chain.includes(key)?'DXF 块包含循环引用':'DXF 块嵌套过深');continue;
        }
        const instance=new THREE.Group();instance.name=name;
        const content=new THREE.Group(), transform=new THREE.Group();
        const matrix=ocs(e), firstEntity=entities, firstVertex=total;
        const child={
          dimension:dimension || context.dimension, color:color(e),
          layer:layerName==='0'?context.layer||'0':layerName,
          attributeTags:new Set(attributes.map(a=>String(a.tag||'').toUpperCase())),
        };
        if(dimension){
          // Saved picture primitives already contain the dimension's position.
          const offset=vec(e.insertionPoint);
          const tilted=e.extrusionDirection && (e.extrusionDirection.x || e.extrusionDirection.y || e.extrusionDirection.z<0);
          if(tilted) offset.z+=e.middleOfText?.z||0;
          transform.position.copy(offset);
        }else{
          transform.position.copy(vec(e.position));transform.rotation.z=THREE.MathUtils.degToRad(e.rotation||0);
          transform.scale.set(e.xScale??1,e.yScale??1,e.zScale??1);
          content.position.copy(vec(block?.position)).negate();
        }
        transform.applyMatrix4(matrix);
        add(block?.entities,content,[...chain,key],child);
        if(content.children.length){transform.add(content);instance.add(transform);}
        // An attached attribute is already transformed by its own INSERT.
        // A label in a nested block still inherits all outer block transforms.
        if(attributes.length) add(attributes,instance,[...chain,key],child);
        if(!instance.children.length) continue;
        parent.add(instance);
        const cols=e.columnSpacing?Math.max(1,e.columnCount||1):1;
        const rows=e.rowSpacing?Math.max(1,e.rowCount||1):1;
        const extra=cols*rows-1;
        if(extra){
          entities+=extra*(1+entities-firstEntity);
          if(entities>100000) throw new Error('DXF 图元过多');
          countVertices(extra*(total-firstVertex));
          const rotation=new THREE.Matrix4().makeRotationZ(THREE.MathUtils.degToRad(e.rotation||0));
          for(let row=0;row<rows;row++) for(let col=0;col<cols;col++){
            if(!row && !col) continue;
            const copy=instance.clone();
            copy.position.set(col*(e.columnSpacing||0),row*(e.rowSpacing||0),0).applyMatrix4(rotation).applyMatrix4(matrix);
            parent.add(copy);
          }
        }
        continue;
      }
      if(e.type==='ATTRIB' || e.type==='ATTDEF'){
        const definition=e.type==='ATTDEF', tag=String(e.tag||'').toUpperCase();
        if(e.invisible || (definition && context.attributeTags && (!e.constant || context.attributeTags.has(tag)))) continue;
        if(e.attributeWarning){warnings.add(e.attributeWarning);continue;}
        const standalone=definition && !context.attributeTags;
        const multiline=!standalone && e.mtext;
        const text=multiline || {...e,type:'TEXT',text:standalone?e.tag:e.text};
        try{
          const legacy=legacyTxtStyles.has(String(text.styleName||e.styleName||'STANDARD').toUpperCase());
          const label=cadLabel(text,color(e),legacy,!!multiline);
          if(!label) continue;
          if(multiline){
            // MTEXT insertion and direction are already world coordinates.
            const basis=ocs(text);
            const normal=new THREE.Vector3().setFromMatrixColumn(basis,2);
            const x=text.directionVector?vec(text.directionVector).projectOnPlane(normal):new THREE.Vector3();
            if(x.lengthSq()>0){
              x.normalize();basis.makeBasis(x,new THREE.Vector3().crossVectors(normal,x),normal);
              label.quaternion.setFromRotationMatrix(basis);
            }else label.quaternion.premultiply(new THREE.Quaternion().setFromRotationMatrix(basis));
          }else label.applyMatrix4(ocs(e));
          parent.add(label);
        }catch(error){warnings.add(error.message);}
        continue;
      }
      if(['TEXT','MTEXT'].includes(e.type)){
        if(context.dimension) {
          try {const label=cadLabel(e,color(e),legacyTxtStyles.has(String(e.styleName||'STANDARD').toUpperCase()));if(label)parent.add(label);}
          catch(error){warnings.add(error.message);}
        }else text(e,parent);
        continue;
      }
      if (e.type==='HATCH') {
        if (e.hatchWarning) {warnings.add(e.hatchWarning);continue;}
        const hatch = e.hatchGeometry;
        if (!hatch) continue;
        const transform = ocs(e), z = e.elevation || 0;
        for (const key of ['vertices','segments','dots']) {
          const xy = hatch[key];
          if (!xy?.length) continue;
          countVertices(xy.length/2);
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
      if(e.type==='POINT'){countVertices(1);const g=new THREE.BufferGeometry().setFromPoints([vec(e.position)]);parent.add(new THREE.Points(g,new THREE.PointsMaterial({color:color(e),size:3,sizeAttenuation:false})));continue;}
      if(['3DFACE','SOLID'].includes(e.type)){
        const solid=e.type==='SOLID', vertices=solid?e.points:e.vertices;
        if(!vertices || ![0,1,2].every(i=>vertices[i]))continue;
        const order=vertices[3]?(solid?[0,1,3,0,3,2]:[0,1,2,0,2,3]):[0,1,2];
        countVertices(order.length);
        const points=order.map(i=>vec(vertices[i]));
        if(solid){const matrix=ocs(e);for(const p of points)p.applyMatrix4(matrix);}
        const g=new THREE.BufferGeometry().setFromPoints(points);g.computeVertexNormals();
        const Material=context.dimension?THREE.MeshBasicMaterial:THREE.MeshStandardMaterial;
        parent.add(new THREE.Mesh(g,new Material({color:color(e),side:THREE.DoubleSide})));continue;
      }
      // Architectural ticks and tapered arrows can be a single wide polyline segment.
      if(context.dimension && e.type==='LWPOLYLINE' && e.vertices?.length===2 && !e.shape){
        const [a,b]=e.vertices, startWidth=e.width||a.startWidth||0, endWidth=e.width||a.endWidth||0;
        if(!a.bulge && (startWidth>0 || endWidth>0)){
          const start=new THREE.Vector3(a.x,a.y,e.elevation||0),end=new THREE.Vector3(b.x,b.y,e.elevation||0);
          const normal=new THREE.Vector3(a.y-b.y,b.x-a.x,0).normalize();
          countVertices(4);
          const corners=[start.clone().addScaledVector(normal,startWidth/2),start.clone().addScaledVector(normal,-startWidth/2),
            end.clone().addScaledVector(normal,-endWidth/2),end.clone().addScaledVector(normal,endWidth/2)];
          const matrix=ocs(e);
          const g=new THREE.BufferGeometry().setFromPoints(corners.map(p=>p.applyMatrix4(matrix)));
          g.setIndex([0,1,2,0,2,3]);
          parent.add(new THREE.Mesh(g,new THREE.MeshBasicMaterial({color:color(e),side:THREE.DoubleSide})));
          continue;
        }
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
  // Additional paper layouts are stored in separate, unreferenced blocks.
  const otherSheets=[...blocks.entries()].filter(([name,block])=>
    /^[*$]PAPER_SPACE.+$/.test(name) && block.entities?.length);
  if (otherSheets.length) warnings.add(`另有 ${otherSheets.length} 个图纸布局未展开`);
  if (warnings.size) {
    let hasGeometry = false;
    group.traverse(object => { if (object.geometry) hasGeometry = true; });
    if (!hasGeometry) throw new Error([...warnings].join('；'));
  }
  group.userData.previewWarnings=[...warnings];return group;
}
