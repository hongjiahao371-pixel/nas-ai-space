import { ShapeUtils, Vector2, Vector3 } from './vendor/three/three.core.js';

const MAX_VERTICES = 2_000_000;
const DEFAULT_COLOR = [0.48, 0.56, 0.96];

export function decodeModelText(buffer) {
  const bytes = new Uint8Array(buffer);
  let encoding = 'utf-8';
  if (bytes[0] === 0xfe && bytes[1] === 0xff) encoding = 'utf-16be';
  if (bytes[0] === 0xff && bytes[1] === 0xfe) encoding = 'utf-16le';
  return new TextDecoder(encoding).decode(bytes);
}

function reference(token, length) {
  const number = Number(token);
  const index = number < 0 ? length + number : number - 1;
  if (!Number.isSafeInteger(number) || index < 0 || index >= length) throw new Error('OBJ 引用了不存在的顶点或法线');
  return index;
}

function triangulate(face, vertices) {
  if (face.length === 3) return [[0, 1, 2]];
  // Project onto the dominant plane so concave outlines keep their shape.
  const normal = [0, 0, 0];
  for (let i = 0; i < face.length; i++) {
    const a = vertices[face[i]], b = vertices[face[(i + 1) % face.length]];
    for (let k = 0; k < 3; k++) {
      const u = (k + 1) % 3, v = (k + 2) % 3;
      normal[k] += (a[u] - b[u]) * (a[v] + b[v]);
    }
  }
  const magnitude = normal.map(Math.abs);
  const axis = magnitude.indexOf(Math.max(...magnitude));
  const outline = face.map(i => new Vector2(vertices[i][(axis + 1) % 3], vertices[i][(axis + 2) % 3]));
  const triangles = ShapeUtils.triangulateShape(outline, []);
  if (normal[axis] < 0) triangles.forEach(triangle => triangle.reverse());
  return triangles;
}

export function parseObj(text) {
  const vertices = [], normals = [], colors = new Map();
  const triangles = [], normalIndices = [], lines = [], points = [];
  let hasElements = false;
  let hasFreeform = false;
  for (const raw of text.replace(/\\\r?\n/g, ' ').split(/\r\n?|\n/)) {
    const line = raw.split('#', 1)[0].trim();
    if (!line) continue;
    const [type, ...fields] = line.split(/\s+/);
    if (type === 'v' || type === 'vn') {
      const values = fields.slice(0, 3).map(Number);
      if (values.length < 3 || !values.every(Number.isFinite)) throw new Error('OBJ 包含无效坐标或法线');
      const dest = type === 'v' ? vertices : normals;
      if (dest.length >= MAX_VERTICES) throw new Error('OBJ 超过 200 万顶点或法线，请先简化');
      if (type === 'v' && fields.length >= 6) {
        const rgb = fields.slice(3, 6).map(Number);
        if (rgb.every(value => Number.isFinite(value) && value >= 0 && value <= 1)) colors.set(dest.length, rgb);
      }
      dest.push(values);
      continue;
    }
    if (['curv', 'curv2', 'surf'].includes(type)) hasFreeform = true;
    if (!['f', 'l', 'p'].includes(type)) continue;
    hasElements = true;
    let needed = fields.length;
    if (type === 'f') needed = 3 * (fields.length - 2);
    if (type === 'l') needed = 2 * (fields.length - 1);
    if (needed <= 0) throw new Error('OBJ 面、线或点的数据不完整');
    if (triangles.length + lines.length + points.length + needed > MAX_VERTICES) throw new Error('OBJ 展开后超过 200 万顶点，请先简化');
    const parts = fields.map(field => field.split('/'));
    const indices = parts.map(part => reference(part[0], vertices.length));
    if (type === 'f') {
      const faceNormals = parts.map(part => part[2] ? reference(part[2], normals.length) : -1);
      for (const triangle of triangulate(indices, vertices)) {
        for (const corner of triangle) {
          triangles.push(indices[corner]);
          normalIndices.push(faceNormals[corner]);
        }
      }
    } else if (type === 'l') {
      for (let i = 1; i < indices.length; i++) lines.push(indices[i - 1], indices[i]);
    } else {
      for (const index of indices) points.push(index);
    }
  }
  if (!hasElements && hasFreeform) throw new Error('OBJ 自由曲线或曲面需要先转换为折线或多边形网格');
  if (!hasElements) {
    for (let i = 0; i < vertices.length; i++) points.push(i);
  }
  return {vertices, colors, normals, triangles, normalIndices, lines, points, hasFreeform};
}

export function prepareGeometry({vertices, triangles, colors, normals, normalIndices, lines = [], points = []}) {
  if (!triangles.length && !lines.length && !points.length) throw new Error('模型中没有可显示的面、线或点');
  const low = [Infinity, Infinity, Infinity], high = [-Infinity, -Infinity, -Infinity];
  for (const group of [triangles, lines, points]) {
    for (const index of group) {
      for (let k = 0; k < 3; k++) {
        low[k] = Math.min(low[k], vertices[index][k]);
        high[k] = Math.max(high[k], vertices[index][k]);
      }
    }
  }
  const center = low.map((value, k) => value / 2 + high[k] / 2);
  const span = Math.max(...high.map((value, k) => value / 2 - low[k] / 2)) || 1;
  function batch(indices, surface) {
    const positions = new Float32Array(indices.length * 3);
    const rgb = colors?.size ? new Float32Array(positions.length) : null;
    const lighting = surface ? new Float32Array(positions.length) : null;
    for (let i = 0; i < indices.length; i++) {
      const index = indices[i];
      for (let k = 0; k < 3; k++) positions[i * 3 + k] = (vertices[index][k] - center[k]) / span;
      if (rgb) rgb.set(colors.get(index) || DEFAULT_COLOR, 3 * i);
    }
    if (lighting) {
      const a = new Vector3(), b = new Vector3(), c = new Vector3();
      for (let i = 0; i < indices.length; i += 3) {
        a.fromArray(positions, i * 3);
        b.fromArray(positions, (i + 1) * 3).sub(a);
        c.fromArray(positions, (i + 2) * 3).sub(a);
        const flat = b.cross(c).normalize();
        for (let j = i; j < i + 3; j++) {
          const normal = normals?.[normalIndices?.[j]];
          if (normal) lighting.set(normal, j * 3);
          else flat.toArray(lighting, j * 3);
        }
      }
    }
    return {positions, normals: lighting, colors: rgb};
  }
  return {surface: batch(triangles, true), lines: batch(lines, false), points: batch(points, false)};
}
