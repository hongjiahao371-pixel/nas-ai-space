import * as THREE from './vendor/three/three.module.js';
import {calcBasisFunctions} from './vendor/three/NURBSUtils.js';

function validPoint(p) {
  return Number.isFinite(p.x) && Number.isFinite(p.y) && Number.isFinite(p.z);
}

function fitSplinePaths(entity) {
  const closed = Boolean(entity.closed || entity.periodic);
  const raw = entity.fitPoints;
  if (raw.length < 2 || raw.length > 32768) throw new Error('样条曲线的拟合点数量不在预览范围内');
  const points = raw.map(p => {
    if (![p.x, p.y, p.z ?? 0].every(Number.isFinite)) throw new Error('样条曲线的拟合点坐标无效');
    return new THREE.Vector3(p.x, p.y, p.z ?? 0);
  });

  if (closed) {
    if (points[0].equals(points.at(-1))) points.pop();
    if (points.length < 3) throw new Error('闭合样条曲线至少需要三个拟合点');
    points.push(points[0]);
  }
  const tangent = value => {
    if (!value) return null;
    const direction = new THREE.Vector3(value.x, value.y, value.z ?? 0);
    if (!validPoint(direction)) throw new Error('样条曲线的端点切线无效');
    const scale = Math.max(Math.abs(direction.x), Math.abs(direction.y), Math.abs(direction.z));
    return scale ? direction.set(direction.x/scale, direction.y/scale, direction.z/scale).normalize() : null;
  };
  const start = tangent(entity.startTangent);
  let end = tangent(entity.endTangent);
  if (entity.periodic && start && end) {
    if (start.dot(end) < 1 - 1e-8) throw new Error('周期样条曲线的起止切线方向冲突，请核对接缝或提供控制点');
    end = start;
  }
  const periodic = closed && !start && !end;

  // Parameterize by chord length. Solve for second derivatives in each axis:
  // an unspecified endpoint is natural, an explicit tangent fixes its direction.
  const count = points.length;
  const lengths = [], slopes = [], second = [];
  for (let i = 0; i + 1 < count; i++) {
    const chord = new THREE.Vector3().subVectors(points[i+1], points[i]);
    const length = chord.length();
    if (!Number.isFinite(length) || length === 0) throw new Error('样条曲线含有重合或无效的相邻拟合点');
    lengths.push(length);
    slopes.push(chord.divideScalar(length));
  }
  if (closed && (entity.linear || entity.degreeOfSplineCurve === 1)) return [points];
  if (closed && entity.degreeOfSplineCurve != null && entity.degreeOfSplineCurve !== 3) {
    throw new Error('缺少控制点的闭合样条曲线仅支持一次和三次拟合');
  }
  // Solve the open tridiagonal system first. For a periodic fit, track the
  // contribution of a shared, unknown second derivative at the seam.
  const seam = periodic ? new Float64Array(count) : null;
  const diagonal = new Float64Array(count);
  const upper = new Float64Array(count);
  for (let i = 0; i < count; i++) {
    let lower = 0;
    const rhs = new THREE.Vector3();
    if (i === 0 || i === count - 1) {
      const last = i !== 0;
      const direction = last ? (end || (closed && start)) : (start || (closed && end));
      diagonal[i] = 1;
      if (periodic) {
        seam[i] = 1;
      } else if (direction) {
        const j = last ? i - 1 : 0;
        lower = last ? lengths[j] : 0;
        upper[i] = last ? 0 : lengths[j];
        diagonal[i] = 2 * lengths[j];
        rhs.subVectors(direction, slopes[j]).multiplyScalar(last ? 6 : -6);
      }
    } else {
      lower = lengths[i-1];
      upper[i] = lengths[i];
      diagonal[i] = 2 * (lower + upper[i]);
      rhs.subVectors(slopes[i], slopes[i-1]).multiplyScalar(6);
    }
    if (lower) {
      const ratio = lower / diagonal[i-1];
      diagonal[i] -= ratio * upper[i-1];
      rhs.addScaledVector(second[i-1], -ratio);
      if (seam) seam[i] -= ratio * seam[i-1];
    }
    second.push(rhs);
  }
  for (let i = count - 1; i >= 0; i--) {
    if (i + 1 < count) second[i].addScaledVector(second[i+1], -upper[i]);
    second[i].divideScalar(diagonal[i]);
    if (seam) seam[i] = (seam[i] - upper[i] * (seam[i+1] ?? 0)) / diagonal[i];
  }

  if (seam) {
    const lastSpan = lengths.length - 1, first = lengths[0], last = lengths[lastSpan];
    // Match first derivatives of the arriving and departing cubic. Both ends
    // already have the same position and the same unknown second derivative.
    const curvature = new THREE.Vector3().subVectors(slopes[0], slopes[lastSpan]).multiplyScalar(6)
      .addScaledVector(second[1], -first).addScaledVector(second[lastSpan], -last)
      .divideScalar(2*(first+last) + first*seam[1] + last*seam[lastSpan]);
    for (let i = 0; i < count; i++) second[i].addScaledVector(curvature, seam[i]);
  }

  const path = [points[0]];
  const steps = Math.min(24, Math.floor(65535 / lengths.length));
  for (let i = 0; i < lengths.length; i++) {
    const scale = lengths[i] ** 2 / 6;
    for (let j = 1; j <= steps; j++) {
      const t = j / steps, a = 1 - t;
      const p = points[i].clone().lerp(points[i+1], t)
        .addScaledVector(second[i], (a*a*a-a)*scale)
        .addScaledVector(second[i+1], (t*t*t-t)*scale);
      if (!validPoint(p)) throw new Error('样条曲线的计算坐标无效');
      path.push(p);
    }
  }
  return [path];
}

// Evaluate each nonempty knot span on its own. Periodic curves may have knots
// outside the active domain, and a full knot multiplicity separates two paths.
export function dxfSplinePaths(entity) {
  const {controlPoints: controls = [], knotValues: knots = [], weights = [], degreeOfSplineCurve: degree} = entity;
  if (!controls.length && entity.fitPoints?.length) return fitSplinePaths(entity);
  if (!Number.isInteger(degree) || degree < 1 || controls.length <= degree ||
      knots.length !== controls.length + degree + 1) throw new Error('样条曲线的阶数、控制点或节点数量不匹配');
  if (degree > 32 || controls.length > 32768) throw new Error('样条曲线过于复杂，请先简化');
  if (controls.some(p => ![p.x, p.y, p.z ?? 0].every(Number.isFinite))) throw new Error('样条曲线的控制点坐标无效');
  if (weights.length && (weights.length !== controls.length || weights.some(w => !Number.isFinite(w) || w <= 0))) {
    throw new Error('样条曲线的权重缺失或无效');
  }
  const spans = [];
  let multiplicity = 0;
  for (let i = 0; i < knots.length; i++) {
    const value = knots[i];
    multiplicity = value === knots[i - 1] ? multiplicity + 1 : 1;
    if (!Number.isFinite(value) || value < knots[i - 1] || multiplicity > degree + 1) {
      throw new Error('样条曲线的节点序列无效');
    }
    if (i >= degree && i < controls.length && value < knots[i + 1]) spans.push(i);
  }
  if (!spans.length) throw new Error('样条曲线缺少有效的节点区间');
  const steps = degree === 1 ? 1 : Math.min(24, Math.floor(65536 / spans.length) - 1);
  const paths = [];
  let path, previous;
  for (const span of spans) {
    const separate = previous === undefined || span - previous >= degree + 1;
    if (separate) {
      path = [];
      paths.push(path);
    }
    for (let step = separate ? 0 : 1; step <= steps; step++) {
      const t = step / steps;
      const basis = calcBasisFunctions(span, (1-t)*knots[span] + t*knots[span+1], degree, knots);
      // The projective point is invariant under a common scale. Scale active
      // weights (excluding zero basis terms at an endpoint) before multiplying.
      let scale = 1;
      if (weights.length) {
        scale = 0;
        for (let j = 0; j <= degree; j++) {
          if (basis[j] > 0) scale = Math.max(scale, weights[span-degree+j]);
        }
      }
      const point = new THREE.Vector3();
      let denominator = 0;
      for (let j = 0; j <= degree; j++) {
        const index = span - degree + j;
        if (basis[j] === 0) continue;
        const factor = basis[j] * ((weights[index] ?? 1) / scale);
        const p = controls[index];
        point.x += factor * p.x;
        point.y += factor * p.y;
        point.z += factor * (p.z ?? 0);
        denominator += factor;
      }
      point.divideScalar(denominator);
      if (!validPoint(point)) throw new Error('样条曲线的计算坐标无效');
      path.push(point);
    }
    previous = span;
  }
  return paths;
}
