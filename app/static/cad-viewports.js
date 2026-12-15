import * as THREE from './vendor/three/three.module.js';

const vec=p=>new THREE.Vector3(p?.x||0,p?.y||0,p?.z||0);

// Transform a model-space point into a viewport's display coordinate system,
// then apply the saved twist, zoom, and placement on the paper layout.
function viewTransform(v) {
  if (!(v.width>0 && v.height>0 && v.viewHeight>0 && v.center)) throw new Error('图纸视口缺少尺寸或中心');

  const direction=vec(v.direction||{z:1}).normalize();
  if(!direction.lengthSq()) throw new Error('图纸视口的观察方向无效');
  const north=Math.abs(direction.x)<1/64 && Math.abs(direction.y)<1/64 ?
    new THREE.Vector3(0,1,0) : new THREE.Vector3(0,0,1);
  const x=north.cross(direction).normalize(), y=direction.clone().cross(x);
  const axes=new THREE.Matrix4().makeBasis(x,y,direction).transpose();
  const center=vec(v.center), target=vec(v.target), viewCenter=vec(v.viewCenter);
  const scale=v.height/v.viewHeight;
  // Keep coordinates affine for the depth and UV clipping stage. The
  // perspective division is valid only in front of the camera.
  const anchor=new THREE.Vector3(center.x,center.y,0);
  const matrix=new THREE.Matrix4().makeTranslation(center.x-scale*viewCenter.x,center.y-scale*viewCenter.y,0)
    .multiply(new THREE.Matrix4().makeScale(scale,scale,scale))
    .multiply(new THREE.Matrix4().makeRotationZ(THREE.MathUtils.degToRad(v.twist||0)))
    .multiply(axes).multiply(new THREE.Matrix4().makeTranslation(-target.x,-target.y,-target.z));
  if (!(v.flags&1)) return {matrix};
  // VIEWPORT group 16 is the target-to-camera vector. The DXF camera
  // convention uses a 42 mm film diagonal, group 42 gives the focal length.
  const eye=vec(v.direction).length()*scale;
  const focal=Math.hypot(v.width,v.height)*(v.lensLength??50)/42;
  if (![eye,focal].every(n=>Number.isFinite(n)&&n>0)) throw new Error('图纸透视视口缺少有效相机位置或焦距');
  const divide=new THREE.Matrix4().makeTranslation(anchor.x,anchor.y,0)
    .multiply(new THREE.Matrix4().set(focal,0,0,0, 0,focal,0,0, 0,0,focal,0, 0,0,-1,eye))
    .multiply(new THREE.Matrix4().makeTranslation(-anchor.x,-anchor.y,0));
  return {matrix,divide,eye};
}

export function viewportProjection(v) {
  const {matrix,divide}=viewTransform(v);
  return divide ? divide.multiply(matrix) : matrix;
}

// Clip in paper coordinates after projection. Trimming only the endpoints to
// the sheet rectangle would turn a segment entirely outside it into a border.
export function clipPaperLine(a,b,rect) {
  return clipLineToAxes(a,b,[['x',rect.min.x,rect.max.x],['y',rect.min.y,rect.max.y]]);
}

function clipLineToAxes(a,b,axes) {
  let first=0,last=1;
  for (const [axis,min,max] of axes) {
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

function clipPolygon(polygon, distance) {
  if (!polygon.length) return polygon;
  const next=[];
  let previous=polygon.at(-1),old=distance(previous.p);
  for (const current of polygon) {
    const value=distance(current.p);
    if ((value<0)!==(old<0)) {
      const t=old/(old-value);
      next.push({p:previous.p.clone().lerp(current.p,t),uv:previous.uv?.clone().lerp(current.uv,t)});
    }
    if (value>=0) next.push(current);
    previous=current;old=value;
  }
  return next;
}

function depthRange(view) {
  // DXF stores signed distances from the model target towards the camera.
  // viewportProjection applies the paper scale to all three display axes.
  const scale=view.height/view.viewHeight;
  const front=(view.frontClip ?? 0)*scale, back=(view.backClip ?? 0)*scale;
  const hasFront=Boolean(view.flags&2), hasBack=Boolean(view.flags&4);
  if ((hasFront && !Number.isFinite(front)) || (hasBack && !Number.isFinite(back))
      || (hasFront && hasBack && back>front)) throw new Error('视口的前后裁剪面距离无效');
  return {front:hasFront?front:Infinity,back:hasBack?back:-Infinity};
}

// Emit only the visible part of the model in sheet coordinates. Baking the
// clip also keeps hidden geometry out of the sheet's fit-to-view bounds.
export function projectPaperViewport(source,view,outline,budget) {
  const {matrix:projection,divide,eye}=viewTransform(view);
  const range=depthRange(view);
  const back=range.back;
  const front=divide ? Math.min(view.flags&16 ? range.front : Infinity,eye*(1-1e-6)) : range.front;
  if(front<back) throw new Error('透视视口的后裁剪面位于相机后方');
  const display=p=>divide?p.clone().applyMatrix4(divide):p;
  const region=clipRegion(view,outline),result=new THREE.Group();
  const depthAxes=divide || (view.flags&6) ? [['z',back,front]] : [];
  const axes=[['x',region.rect.min.x,region.rect.max.x],['y',region.rect.min.y,region.rect.max.y],...depthAxes];
  const depthPlanes=[];
  if (Number.isFinite(front)) depthPlanes.push(p=>front-p.z);
  if (Number.isFinite(back)) depthPlanes.push(p=>p.z-back);
  const outlines=region.parts.map(part=>part.map((a,i)=>{
    const b=part[(i+1)%part.length];
    return p=>sided(a,b,p);
  }));
  result.name='VIEWPORT '+(view.handle||'');
  const materialCache=new Map();
  source.updateMatrixWorld(true);
  source.traverse(node=>{
    if(!node.geometry) return;
    const pos=node.geometry.getAttribute('position'),uv=node.geometry.getAttribute('uv'),index=node.geometry.index;
    const edges=region.parts.reduce((sum,p)=>sum+p.length,0);
    budget.work+=(node.geometry.index?.count??pos.count)*((region.rectangular?1:edges)+depthPlanes.length);
    if(budget.work>30000000) throw new Error('图纸视口图元过于密集');
    const matrix=new THREE.Matrix4().multiplyMatrices(projection,node.matrixWorld);
    const points=Array.from({length:pos.count},(_,i)=>new THREE.Vector3().fromBufferAttribute(pos,i).applyMatrix4(matrix));
    const count=index?.count??pos.count,at=i=>index?index.getX(i):i;
    const bounds=new THREE.Box2().setFromPoints(points);
    if(!divide && !region.rect.intersectsBox(bounds)) return;
    const output=[],coords=[];
    const emit=(point,tex)=>{
      if(++budget.vertices>2000000) throw new Error('图纸投影超过 200 万顶点');
      output.push(point.x,point.y,0);
      if(tex) coords.push(tex.x,tex.y);
    };
    if(node.isLine){
      const segment=(a,b)=>{
        if(divide){
          const clipped=clipLineToAxes(a,b,depthAxes);
          if(!clipped) return;
          [a,b]=clipped.map(display);
        }
        if(region.rectangular){
          const clipped=clipLineToAxes(a,b,divide?axes.slice(0,2):axes);
          if(clipped){emit(clipped[0]);emit(clipped[1]);}
          return;
        }
        if (!divide && depthAxes.length) {
          const clipped=clipLineToAxes(a,b,depthAxes);
          if (!clipped) return;
          [a,b]=clipped;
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
      for(const point of points) {
        if(point.z<back || point.z>front) continue;
        const projected=display(point);
        if(outlines.some(planes=>planes.every(distance=>distance(projected)>=0))) emit(projected);
      }
    }else if(node.isMesh){
      for(let i=0;i+2<count;i+=3){
        const triangle=[at(i),at(i+1),at(i+2)].map(j=>({p:points[j],uv:uv?new THREE.Vector2().fromBufferAttribute(uv,j):null}));
        const slice=depthPlanes.reduce(clipPolygon,triangle);
        if (slice.length<3) continue;
        if(divide) for(const vertex of slice) vertex.p=display(vertex.p);
        for(const planes of outlines){
          const clipped=planes.reduce(clipPolygon,slice);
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
