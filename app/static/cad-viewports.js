import * as THREE from './vendor/three/three.module.js';

const vec=p=>new THREE.Vector3(p?.x||0,p?.y||0,p?.z||0);

// Transform a model-space point into a viewport's display coordinate system,
// then apply the saved twist, zoom, and placement on the paper layout.
export function viewportProjection(v) {
  if (!(v.width>0 && v.height>0 && v.viewHeight>0 && v.center)) throw new Error('图纸视口缺少尺寸或中心');
  if (v.flags&1) throw new Error('透视视口暂未投影');
  const direction=vec(v.direction||{z:1}).normalize();
  if(!direction.lengthSq()) throw new Error('图纸视口的观察方向无效');
  const north=Math.abs(direction.x)<1/64 && Math.abs(direction.y)<1/64 ?
    new THREE.Vector3(0,1,0) : new THREE.Vector3(0,0,1);
  const x=north.cross(direction).normalize(), y=direction.clone().cross(x);
  const axes=new THREE.Matrix4().makeBasis(x,y,direction).transpose();
  const center=vec(v.center), target=vec(v.target), viewCenter=vec(v.viewCenter);
  const scale=v.height/v.viewHeight;
  return new THREE.Matrix4().makeTranslation(center.x-scale*viewCenter.x,center.y-scale*viewCenter.y,0)
    .multiply(new THREE.Matrix4().makeScale(scale,scale,scale))
    .multiply(new THREE.Matrix4().makeRotationZ(THREE.MathUtils.degToRad(v.twist||0)))
    .multiply(axes).multiply(new THREE.Matrix4().makeTranslation(-target.x,-target.y,-target.z));
}

// Clip in paper coordinates after projection. Trimming only the endpoints to
// the sheet rectangle would turn a segment entirely outside it into a border.
export function clipPaperLine(a,b,rect) {
  let first=0,last=1;
  for (const [axis,min,max] of [['x',rect.min.x,rect.max.x],['y',rect.min.y,rect.max.y]]) {
    const delta=b[axis]-a[axis];
    if (!delta) {
      if (a[axis]<min || a[axis]>max) return null;
      continue;
    }
    const t0=(min-a[axis])/delta,t1=(max-a[axis])/delta;
    first=Math.max(first,Math.min(t0,t1));
    last=Math.min(last,Math.max(t0,t1));
    if (first>last) return null;
  }
  return [a.clone().lerp(b,first),a.clone().lerp(b,last)];
}

function positiveArea(points) {
  return THREE.ShapeUtils.area(points)>0 ? points : points.slice().reverse();
}

function clipRegion(view, outline) {
  const low=new THREE.Vector2(view.center.x-view.width/2,view.center.y-view.height/2);
  const high=new THREE.Vector2(view.center.x+view.width/2,view.center.y+view.height/2);
  const corners=[low,new THREE.Vector2(high.x,low.y),high,new THREE.Vector2(low.x,high.y)];
  const rect=new THREE.Box2(low,high);
  if(!outline) return {rect,parts:[corners],rectangular:true};
  const points=positiveArea(outline);
  const convex=points.every((p,i)=>{
    const prev=points[(i+points.length-1)%points.length], next=points[(i+1)%points.length];
    return (p.x-prev.x)*(next.y-p.y)-(p.y-prev.y)*(next.x-p.x)>=-1e-10;
  });
  if(convex) return {rect,parts:[points],rectangular:false};
  const faces=THREE.ShapeUtils.triangulateShape(points,[]);
  if(!faces.length) throw new Error('图纸视口裁剪边界无法解析');
  return {rect,parts:faces.map(face=>positiveArea(face.map(i=>points[i]))),rectangular:false};
}

function sided(a,b,p) {return (b.x-a.x)*(p.y-a.y)-(b.y-a.y)*(p.x-a.x);}

function clipInterval(start,end,part) {
  let low=0,high=1;
  for(let i=0;i<part.length;i++){
    const a=part[i],b=part[(i+1)%part.length],s=sided(a,b,start),t=sided(a,b,end);
    if(s<0 && t<0) return null;
    if(s<0) low=Math.max(low,s/(s-t));
    if(t<0) high=Math.min(high,s/(s-t));
    if(low>high) return null;
  }
  return [low,high];
}

function clipTriangle(polygon,part) {
  for(let i=0;i<part.length && polygon.length;i++){
    const a=part[i],b=part[(i+1)%part.length],next=[];
    let previous=polygon.at(-1),old=sided(a,b,previous.p);
    for(const current of polygon){
      const value=sided(a,b,current.p);
      if((value<0)!==(old<0)){
        const t=old/(old-value);
        next.push({p:previous.p.clone().lerp(current.p,t),uv:previous.uv?.clone().lerp(current.uv,t)});
      }
      if(value>=0) next.push(current);
      previous=current;old=value;
    }
    polygon=next;
  }
  return polygon;
}

// Emit only the visible part of the model in sheet coordinates. Baking the
// clip also keeps hidden geometry out of the sheet's fit-to-view bounds.
export function projectPaperViewport(source,view,outline,budget) {
  const projection=viewportProjection(view);
  if(view.flags&6) throw new Error('带前后深度裁剪的视口暂未投影');
  const region=clipRegion(view,outline),result=new THREE.Group();
  result.name='VIEWPORT '+(view.handle||'');
  const materialCache=new Map();
  source.updateMatrixWorld(true);
  source.traverse(node=>{
    if(!node.geometry) return;
    const pos=node.geometry.getAttribute('position'),uv=node.geometry.getAttribute('uv'),index=node.geometry.index;
    const edges=region.parts.reduce((sum,p)=>sum+p.length,0);
    budget.work+=(node.geometry.index?.count??pos.count)*(region.rectangular?1:edges);
    if(budget.work>30000000) throw new Error('图纸视口图元过于密集');
    const matrix=new THREE.Matrix4().multiplyMatrices(projection,node.matrixWorld);
    const points=Array.from({length:pos.count},(_,i)=>new THREE.Vector3().fromBufferAttribute(pos,i).applyMatrix4(matrix));
    const count=index?.count??pos.count,at=i=>index?index.getX(i):i;
    const bounds=new THREE.Box2().setFromPoints(points);
    if(!region.rect.intersectsBox(bounds)) return;
    const output=[],coords=[];
    const emit=(point,tex)=>{
      if(++budget.vertices>2000000) throw new Error('图纸投影超过 200 万顶点');
      output.push(point.x,point.y,0);
      if(tex) coords.push(tex.x,tex.y);
    };
    if(node.isLine){
      const segment=(a,b)=>{
        if(region.rectangular){
          const clipped=clipPaperLine(a,b,region.rect);
          if(clipped){emit(clipped[0]);emit(clipped[1]);}
          return;
        }
        const ranges=region.parts.map(part=>clipInterval(a,b,part)).filter(Boolean).sort((p,q)=>p[0]-q[0]);
        for(let i=0;i<ranges.length;i++){
          const start=ranges[i][0];let end=ranges[i][1];
          while(i+1<ranges.length && ranges[i+1][0]<=end+1e-10) end=Math.max(end,ranges[++i][1]);
          emit(a.clone().lerp(b,start));emit(a.clone().lerp(b,end));
        }
      };
      for(let i=1;i<count;i+=node.isLineSegments?2:1) segment(points[at(i-1)],points[at(i)]);
      if(node.isLineLoop && count>1) segment(points[at(count-1)],points[at(0)]);
    }else if(node.isPoints){
      for(const point of points) if(region.parts.some(part=>part.every((a,i)=>sided(a,part[(i+1)%part.length],point)>=0))) emit(point);
    }else if(node.isMesh){
      for(let i=0;i+2<count;i+=3){
        const triangle=[at(i),at(i+1),at(i+2)].map(j=>({p:points[j],uv:uv?new THREE.Vector2().fromBufferAttribute(uv,j):null}));
        for(const part of region.parts){
          const clipped=clipTriangle(triangle,part);
          for(let j=1;j+1<clipped.length;j++) for(const v of [clipped[0],clipped[j],clipped[j+1]]) emit(v.p,v.uv);
        }
      }
    }
    if(!output.length) return;
    const geometry=new THREE.BufferGeometry();
    geometry.setAttribute('position',new THREE.Float32BufferAttribute(output,3));
    if(coords.length) geometry.setAttribute('uv',new THREE.Float32BufferAttribute(coords,2));
    let mat=node.material;
    if(node.isMesh && !mat.isMeshBasicMaterial){
      if(!materialCache.has(mat)) materialCache.set(mat,new THREE.MeshBasicMaterial({color:mat.color,map:mat.map,side:THREE.DoubleSide}));
      mat=materialCache.get(mat);
    }
    const object=node.isLine?new THREE.LineSegments(geometry,mat):node.isPoints?new THREE.Points(geometry,mat):new THREE.Mesh(geometry,mat);
    object.name=node.name;object.userData={...node.userData};result.add(object);
  });
  return result;
}
