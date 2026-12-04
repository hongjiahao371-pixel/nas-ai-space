import {Vector2, Matrix3, ShapeUtils} from './vendor/three/three.core.js';
import {dxfSplinePaths} from './dxf-splines.js?v=2';
import {HatchCalculator} from './vendor/cad/dxf-hatch/HatchCalculator.js';

const tau = 2 * Math.PI;
const limit = () => new Error('填充区域过于复杂，请先简化图纸');
const invalid = () => new Error('填充边界不完整或坐标无效');
function point(p) {
  if (!p || !Number.isFinite(p.x) || !Number.isFinite(p.y)) throw invalid();
  return new Vector2(p.x,p.y);
}

function arcPoints(center, major, ratio, start, end, ccw) {
  if (![ratio,start,end].every(Number.isFinite) || ratio <= 0 || major.lengthSq() === 0) throw invalid();
  let sweep = (end - start) % tau;
  if (sweep <= 0) sweep += tau;
  const minor = new Vector2(-major.y,major.x).multiplyScalar(ratio);
  const count = Math.max(2,Math.ceil(sweep*32));
  const points = [];
  for (let i=0; i<=count; i++) {
    const angle = start + sweep*i/count;
    points.push(center.clone().addScaledVector(major,Math.cos(angle)).addScaledVector(minor,Math.sin(angle)));
  }
  return ccw ? points : points.reverse();
}

function edgePoints(edge) {
  if (edge.type === 1) return [point(edge.start),point(edge.end)];
  if (edge.type === 4) {
    const paths = dxfSplinePaths(edge);
    if (paths.length !== 1) throw invalid();
    return paths[0].map(point);
  }
  if (edge.type !== 2 && edge.type !== 3) throw new Error('该填充边界类型暂未支持');
  const circle = edge.type === 2;
  const major = circle ? point({x:edge.radius,y:0}) : point(edge.end);
  // DXF represents clockwise hatch angles reflected about the OCS X axis.
  const start = edge.isCcw ? edge.startAngle : -edge.endAngle;
  const end = edge.isCcw ? edge.endAngle : -edge.startAngle;
  // Elliptical HATCH edges store geometric angles, not ellipse parameters.
  const ratio = circle ? 1 : edge.radius;
  const param = angle => Math.atan2(Math.sin(angle)/ratio,Math.cos(angle));
  return arcPoints(point(edge.start),major,ratio,param(start),param(end),edge.isCcw);
}

function polylinePoints(polyline) {
  const vertices = polyline.vertices, points = [];
  if (vertices.length < 2 || vertices.length > 65536) throw invalid();
  for (let i=0; i<vertices.length; i++) {
    const a = point(vertices[i]), b = point(vertices[(i+1)%vertices.length]);
    const bulge = vertices[i].bulge || 0;
    points.push(a);
    if (!bulge) continue;
    const chord = b.clone().sub(a), offset = (1-bulge*bulge)/(4*bulge);
    const center = a.clone().lerp(b,.5).addScaledVector(new Vector2(-chord.y,chord.x),offset);
    const radial = a.clone().sub(center), sweep = 4*Math.atan(bulge);
    const count = Math.ceil(Math.abs(sweep)*32);
    for (let j=1; j<count; j++) {
      points.push(radial.clone().rotateAround(new Vector2(),sweep*j/count).add(center));
    }
    if (points.length > 65536) throw limit();
  }
  return points;
}

function boundaryPoints(loop) {
  if (loop.polyline) return polylinePoints(loop.polyline);
  const points = [];
  if (!loop.edges?.length) throw invalid();
  const near = (a,b) => a.distanceTo(b) <= 1e-8 + 16*Number.EPSILON*Math.max(a.length(),b.length());
  for (const edge of loop.edges) {
    const part = edgePoints(edge);
    if (points.length + part.length > 65536) throw limit();
    if (points.length) {
      if (!near(points.at(-1),part[0]) && near(points.at(-1),part.at(-1))) part.reverse();
      if (!near(points.at(-1),part[0])) throw invalid();
      part.shift();
    }
    for (const p of part) points.push(p);
  }
  if (points.length<3 || !near(points[0],points.at(-1))) throw invalid();
  points.pop();
  return points;
}

function solid(calc) {
  const vertices = [], indices = [];
  for (const {contour,holes} of calc.GetSolidRegions()) {
    const offset = vertices.length / 2;
    const triangles = ShapeUtils.triangulateShape(contour,holes);
    if (!triangles.length) throw invalid();
    for (const ring of [contour,...holes]) for (const p of ring) vertices.push(p.x,p.y);
    for (const tri of triangles) for (const id of tri) indices.push(offset+id);
  }
  return {vertices:new Float64Array(vertices),indices:new Uint32Array(indices)};
}

function patterned(calc,definitions,vertexCount) {
  if (!definitions?.length) throw new Error('图纸缺少内嵌的填充线纹定义');
  const segments = [], dots = [];
  let work = 0;
  for (const def of definitions) {
    const transform = calc.GetLineTransform({patTransform:new Matrix3(),basePoint:point(def.base),angle:def.angle});
    const inverse = transform.clone().invert(), dir = new Vector2(Math.cos(def.angle),Math.sin(def.angle));
    const offset = point(def.offset);
    const dy = dir.cross(offset), dx = dir.dot(offset);
    const box = calc.GetBoundingBox(transform);
    const y0 = box.min.y/dy, y1 = box.max.y/dy;
    const first = dy ? Math.ceil(Math.min(y0,y1)) : 0;
    const last = dy ? Math.floor(Math.max(y0,y1)) : 0;
    const width = box.max.x-box.min.x;
    if (!(width > 0) || !Number.isSafeInteger(first) || !Number.isSafeInteger(last)) throw invalid();
    work += (last-first+1)*vertexCount;
    if (work>8000000) throw limit();
    const left = box.min.x-.05*width, right = box.max.x+.05*width;
    const dashes = def.dashes || [], period = dashes.reduce((sum,d) => sum+Math.abs(d),0);
    if (!Number.isFinite(period) || (dashes.length && !period)) throw invalid();
    for (let i=first; i<=last; i++) {
      const base = i*dx, y = i*dy;
      const vertex = x => new Vector2(x,y).applyMatrix3(inverse);
      for (const [t0,t1] of calc.ClipLine([vertex(left),vertex(right)])) {
        const x0 = left+(right-left)*t0, x1 = left+(right-left)*t1;
        function add(a,b) {
          if (a>b) return;
          const p = vertex(a);
          if (a===b) dots.push(p.x,p.y);
          else {const q=vertex(b);segments.push(p.x,p.y,q.x,q.y);}
          if (segments.length+dots.length>4000000) throw limit();
        }
        if (!period) {add(x0,x1);continue;}
        const start = Math.floor((x0-base)/period), end = Math.floor((x1-base)/period);
        work += (end-start+1)*dashes.length;
        if (!Number.isSafeInteger(start) || !Number.isSafeInteger(end) || work>8000000) throw limit();
        for (let index=start; index<=end; index++) {
          let x = base+index*period;
          for (const dash of dashes) {
            if (dash>=0) add(Math.max(x,x0),Math.min(x+dash,x1));
            x += Math.abs(dash);
          }
        }
      }
    }
  }
  return {segments:new Float64Array(segments),dots:new Float64Array(dots)};
}

export function buildHatch(entity) {
  if (entity.gradient) throw new Error('渐变填充暂未支持');
  const style = entity.hatchStyle ?? 0;
  let paths = (entity.boundaryLoops||[]).filter(loop => !loop.isTextbox);
  if (style===1 || style===2) {
    const keep = paths.filter(loop => loop.isExternal || (style===1 && loop.isOutermost));
    if (keep.length) paths=keep;
  }
  if (!paths.length) throw invalid();
  if (paths.length > 512) throw limit();
  const rings = [];
  let vertexCount = 0;
  for (const path of paths) {
    const ring = boundaryPoints(path);
    if (ring.length<3 || ring.some(p => !Number.isFinite(p.x) || !Number.isFinite(p.y))) throw invalid();
    vertexCount += ring.length;
    if (vertexCount>65536 || vertexCount*paths.length>4000000) throw limit();
    rings.push(ring);
  }
  const calc = new HatchCalculator(rings,style);
  return entity.isSolid ? solid(calc) : patterned(calc,entity.definitionLines,vertexCount);
}
