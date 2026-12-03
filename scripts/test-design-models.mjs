import assert from 'node:assert/strict';
import fs from 'node:fs';
import {USDCParser} from '../app/static/vendor/usd/USDCParser.js';
import {USDComposer} from '../app/static/vendor/usd/USDComposer.js';
import {bindModelGestures} from '../app/static/model-preview-controls.js';
import {decodeModelText, parseObj, prepareGeometry} from '../app/static/obj-geometry.js';
import {parseBlend} from '../app/static/vendor/blend/jsblender.js';
import {checkModelArchive,validateModel} from '../app/static/model-formats.js';
import * as THREE from '../app/static/vendor/three/three.module.js';
const source=fs.readFileSync(new URL('../tests/fixtures/design-preview/inline-vec3d.usdc',import.meta.url));
const bytes=source.buffer.slice(source.byteOffset,source.byteOffset+source.byteLength);
const layer=new USDCParser().parseData(bytes);
assert.deepEqual(layer.specsByPath['/World/Cube.xformOp:translate'].fields.default,[3,0,0]);
const scene=new USDComposer(new THREE.LoadingManager()).compose(layer,{},{});
assert.ok(validateModel(scene)>0);
const bounds=new THREE.Box3().setFromObject(scene);assert.ok(bounds.max.x>3,'inline translation must move the cube');
const huge=bytes.slice(0),view=new DataView(huge),toc=Number(view.getBigUint64(16,true));
view.setBigUint64(toc,0x7fffffffffffffffn,true);
assert.throws(()=>new USDCParser().parseData(huge),/预览限制/);
assert.throws(()=>new USDCParser().parseData(new ArrayBuffer(8)));
assert.throws(()=>parseBlend(new TextEncoder().encode('not a blender file')));
const invalid=new Uint8Array(36);invalid.set(new TextEncoder().encode('BLENDER-v360'));invalid.set(new TextEncoder().encode('DATA'),12);new DataView(invalid.buffer).setUint32(16,0xffffffff,true);
assert.throws(()=>parseBlend(invalid),/block size/);
assert.throws(()=>checkModelArchive(new Uint8Array([80,75,3,4]).buffer),/不完整/);
console.log('USDC inline double3, composed geometry, hostile counts, invalid USD/BLEND/archive: PASS');

const mixedObj = parseObj([
  'v\t0 0 0 1 0 0', 'v 1 0 0', 'v 1 1 0 0 1 0', 'v 0 1 0',
  'vn 0 0 1', 'l -4 -3 -2 # one open path', 'l 4 1', 'p 2', 'f 1//1 2//1 3//1',
].join('\n'));
assert.deepEqual(mixedObj.lines, [0, 1, 1, 2, 3, 0]);
assert.deepEqual(mixedObj.points, [1]);
assert.deepEqual(mixedObj.triangles, [0, 1, 2]);
const batches = prepareGeometry(mixedObj);
assert.deepEqual([...batches.surface.colors.slice(0, 3)], [1, 0, 0]);
assert.deepEqual([...batches.surface.normals], [0, 0, 1, 0, 0, 1, 0, 0, 1]);
assert.deepEqual([...batches.points.positions], [1, -1, 0]);
assert.deepEqual(parseObj('v 1 1 0\nv 3 4 0').points, [0, 1]);
assert.throws(() => parseObj('v 0 0 0\nl 1 2'), /不存在的顶点/);
assert.throws(() => prepareGeometry(parseObj('# empty')), /没有可显示/);
assert.throws(() => parseObj('v 0 0 0\nv 1 1 1\ncurv 0 1 1 2'), /自由曲线/);
assert.equal(parseObj('v 0 0 0\nv 1 1 1\nl 1 2\ncurv 0 1 1 2').hasFreeform, true);
assert.equal(decodeModelText(Uint8Array.from([0xfe, 0xff, 0, 118, 0, 32, 0, 49]).buffer), 'v 1');
assert.equal(decodeModelText(Uint8Array.from([0xff, 0xfe, 118, 0, 32, 0, 49, 0]).buffer), 'v 1');

// The notch in this U-shaped polygon must remain empty in both winding orders.
const contour = [[0, 0], [3, 0], [3, 3], [2, 3], [2, 1], [1, 1], [1, 3], [0, 3]];
for (const [order, sign] of [[contour, 1], [[...contour].reverse(), -1]]) {
  const obj = parseObj(order.map(([x, y]) => `v ${x} ${y} 0`).join('\n') + '\nf 1 2 3 4 5 6 7 8');
  assert.equal(obj.triangles.length, 18);
  let area = 0;
  for (let i = 0; i < obj.triangles.length; i += 3) {
    const [a, b, c] = obj.triangles.slice(i, i + 3).map(index => obj.vertices[index]);
    const signed = ((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])) / 2;
    assert.equal(Math.sign(signed), sign);
    area += signed;
  }
  assert.equal(area, sign * 7);
}
console.log('OBJ colors, normals, points, polyline separation, concave faces and UTF-16: PASS');

const canvas = new EventTarget();
canvas.setPointerCapture = () => {};
canvas.getBoundingClientRect = () => ({left: 0, top: 0, width: 100, height: 100});
const orbit = [], combined = [];
const gestures = bindModelGestures(canvas, (...args) => orbit.push(args), (...args) => combined.push(args));
function touch(type, pointerId, clientX, clientY) {
  const event = Object.assign(new Event(type), {pointerId, clientX, clientY, pointerType: 'touch', button: 0});
  canvas.dispatchEvent(event);
}
touch('pointerdown', 1, 25, 50);
touch('pointerdown', 2, 75, 50);
touch('pointermove', 2, 85, 50);
assert.deepEqual(combined.pop(), [5, 0, 1.2, {x: 0, y: 0}]);
assert.equal(orbit.length, 0);
touch('pointercancel', 2, 85, 50);
touch('pointermove', 1, 27, 54);
assert.deepEqual(orbit.pop(), [2, 4]);
touch('lostpointercapture', 1, 27, 54);
assert.equal(gestures.active, false);
gestures.dispose();
touch('pointerdown', 1, 25, 50);
assert.equal(gestures.active, false);
console.log('Model gestures: pinch center, zoom, cancellation, orbit handoff and disposal: PASS');
