import assert from 'node:assert/strict';
import {makeWorkspaceLink, parseWorkspaceLink} from '../app/static/workspace-links.js';
const target = {project:2, folder:3, asset:5, version:7, comment:11, time:12.5};
const url = makeWorkspaceLink('https://name:secret@example.test/?token=secret&share=private#old', target);
assert.equal(url, 'https://example.test/#project?project=2&folder=3&asset=5&version=7&comment=11&time=12.5');
assert.deepEqual(parseWorkspaceLink(new URL(url).hash), {view:'project', ...target});
assert.equal(makeWorkspaceLink('http://example.test/path/?token=x', {file:9,time:0}), 'http://example.test/path/#library?file=9&time=0');
for (const hash of ['#project?project=0','#project?project=-1','#project?project=1e4','#project?project=9007199254740992',
  '#project?folder=1','#project?comment=1','#project?project=1&version=4','#home?project=1',
  '#project?file=2','#library?file=2&project=1','#project?project=1&time=Infinity','#project?project=1&time=-1']) {
  assert.throws(() => parseWorkspaceLink(hash), {name:'Error'});
}
console.log('Workspace links: round trip, credential removal, file time, invalid targets passed');

const {checkModelArchive, validateModel, parseExtendedModel} = await import('../app/static/model-formats.js');
const THREE = await import('../app/static/vendor/three/three.module.js');
assert.throws(() => validateModel(new THREE.Group()), /没有可预览/);
const geometry = new THREE.BufferGeometry();
geometry.setAttribute('position',new THREE.Float32BufferAttribute([NaN,0,0],3));
assert.throws(() => validateModel(new THREE.Points(geometry)), /无效坐标/);
await assert.rejects(() => parseExtendedModel(new TextEncoder().encode('PXR-USDC not implemented').buffer,'usd',new THREE.LoadingManager()), /USDC/);
const zip = new ArrayBuffer(100), data = new DataView(zip);
data.setUint32(0,0x04034b50,true); data.setUint32(78,0x06054b50,true);
data.setUint16(88,1,true); data.setUint32(94,20,true);
data.setUint32(20,0x02014b50,true); data.setUint32(44,1024*1024*1024,true);
assert.throws(() => checkModelArchive(zip), /160 MB/);
console.log('Model guards: empty, invalid coordinates, USDC, oversized archive passed');
