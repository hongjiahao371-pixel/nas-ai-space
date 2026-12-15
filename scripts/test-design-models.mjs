import assert from 'node:assert/strict';
import fs from 'node:fs';
import {createRequire} from 'node:module';
import {registerBlockAttributes} from '../app/static/dxf-attributes.js';
import {dimensionTextRows} from '../app/static/cad-annotations.js';
import {restoreDimensionBlocks} from '../app/static/legacy-dwg-blocks.js';
import {registerCadLayouts} from '../app/static/dxf-layouts.js';
import {projectPaperViewport,viewportProjection} from '../app/static/cad-viewports.js';
import {buildCadDocument,buildDxfDrawing} from '../app/static/cad-models.js';
import HatchHandler from '../app/static/vendor/cad/dxf-hatch/hatch.js';
import {buildHatch} from '../app/static/dxf-hatches.js';
import {dxfSplinePaths} from '../app/static/dxf-splines.js';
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

// Parse the same DXF group pairs that the DXF and DWG workers pass to the viewer.
const DxfParser = createRequire(import.meta.url)('../app/static/vendor/cad/dxf-parser/dxf-parser.js');
const arcGroups = [
  [0,'SECTION'], [2,'ENTITIES'], [0,'SPLINE'], [70,4], [71,2], [72,6], [73,3],
  ...[0,0,0,1,1,1].map(k => [40,k]),
  [10,10], [20,0], [41,1], [10,10], [20,10], [41,Math.SQRT1_2], [10,0], [20,10], [41,1],
  [0,'ENDSEC'], [0,'EOF'],
];
const arc = new DxfParser().parseSync(arcGroups.flat().join('\n')).entities[0];
assert.deepEqual(arc.weights, [1, Math.SQRT1_2, 1]);
for (const scale of [1, 1e307, 1e-307]) {
  const [path] = dxfSplinePaths({...arc, weights: arc.weights.map(w => w * scale)});
  assert.ok(path.every(v => Math.abs(v.length() - 10) < 1e-10));
  assert.ok(Math.abs(path[12].x - 10*Math.SQRT1_2) < 1e-10);
}
const plain = dxfSplinePaths({...arc, weights: []})[0];
assert.deepEqual(plain[12].toArray(), [7.5, 7.5, 0]);
const controlPoints = [0,1,2,10,11,12].map(x => ({x, y:0}));
const disconnected = dxfSplinePaths({controlPoints, degreeOfSplineCurve:2, knotValues:[0,0,0,.001,.001,.001,1,1,1]});
assert.deepEqual(disconnected.map(path => [path[0].x, path.at(-1).x]), [[0,2],[10,12]]);
assert.throws(() => dxfSplinePaths({...arc, weights:[.5]}), /权重/);
assert.throws(() => dxfSplinePaths({...arc, knotValues:[0,0,1,-1,1,1]}), /节点序列/);
const fitPoints = [{x:0,y:0}, {x:1,y:1}, {x:2,y:0}];
const natural = dxfSplinePaths({fitPoints})[0];
assert.deepEqual(natural[12].toArray(), [.5,.6875,0]);
assert.deepEqual(natural[24].toArray(), [1,1,0]);
// A closed chord-length fit must interpolate the seam as a cubic span too.
const triangle = [{x:0,y:0}, {x:1,y:2}, {x:3,y:0}];
const loop = dxfSplinePaths({fitPoints:triangle, closed:true})[0];
assert.equal(loop.length, 73);
assert.deepEqual(loop[0].toArray(), loop.at(-1).toArray());
assert.ok(loop[12].distanceTo(new THREE.Vector3(.06985144246311689,1.186244004326567,0)) < 1e-12);
assert.ok(loop[60].distanceTo(new THREE.Vector3(1.55676763583382,-.6360823856691044,0)) < 1e-12);
assert.deepEqual(dxfSplinePaths({fitPoints:[...triangle,triangle[0]], periodic:true})[0], loop);
const square = [{x:0,y:0},{x:1,y:0},{x:1,y:1},{x:0,y:1}];
const squareLoop = dxfSplinePaths({fitPoints:square, periodic:true})[0];
assert.ok(squareLoop[12].distanceTo(new THREE.Vector3(.5,-.1875,0)) < 1e-12);
const tangent = {x:1,y:-1};
assert.deepEqual(dxfSplinePaths({fitPoints:square, periodic:true, startTangent:tangent})[0],
  dxfSplinePaths({fitPoints:square, closed:true, startTangent:tangent, endTangent:tangent})[0]);
const clamped = dxfSplinePaths({fitPoints:square, closed:true, startTangent:{x:0,y:1}})[0];
for (const y of [1e-250,1e250]) {
  assert.deepEqual(dxfSplinePaths({fitPoints:square, periodic:true, startTangent:{x:0,y}})[0], clamped);
}
const edgeDirection = (p0,p1,p2,p3) => p0.clone().multiplyScalar(-11).addScaledVector(p1,18)
  .addScaledVector(p2,-9).addScaledVector(p3,2).normalize();
assert.ok(edgeDirection(...clamped.slice(0,4)).y > .999999);
assert.ok(edgeDirection(...clamped.slice(-4).reverse()).y < -.999999);
assert.deepEqual(dxfSplinePaths({fitPoints:square, closed:true, degreeOfSplineCurve:1})[0].map(p=>p.toArray()),
  [...square,square[0]].map(p=>[p.x,p.y,0]));
assert.throws(() => dxfSplinePaths({fitPoints:square, periodic:true, startTangent:{x:0,y:1}, endTangent:{x:0,y:-1}}), /接缝/);
assert.throws(() => dxfSplinePaths({fitPoints:square.slice(0,2), closed:true}), /三个拟合点/);
assert.throws(() => dxfSplinePaths({fitPoints:[...square,square[0],square[0]], closed:true}), /重合/);
assert.throws(() => dxfSplinePaths({fitPoints:[fitPoints[0], fitPoints[0]]}), /重合/);
console.log('DXF weighted circles, unit weights, knot breaks and fit points: PASS');

// Exercise the production scanner, its HATCH plug-in and the worker geometry builder.
globalThis.DxfParser = DxfParser;
const hatchParser = new DxfParser();
hatchParser.registerEntityHandler(HatchHandler);
const ringGroups = (flags, vertices) => [
  [92,flags], [72,0], [73,1], [93,vertices.length],
  ...vertices.flatMap(([x,y]) => [[10,x],[20,y]]), [97,0],
];
const ringSource = [
  [0,'SECTION'], [2,'ENTITIES'], [0,'HATCH'], [8,'walls'], [10,0],[20,0],[30,0],
  [2,'SOLID'], [70,1], [71,0], [91,2],
  ...ringGroups(3, [[0,0],[10,0],[10,10],[0,10]]),
  ...ringGroups(18, [[3,3],[7,3],[7,7],[3,7]]),
  [75,0], [76,1], [98,0], [0,'ENDSEC'], [0,'EOF'],
];
const hatch = hatchParser.parseSync(ringSource.flat().join('\n')).entities[0];
assert.equal(hatch.layer, 'walls');
assert.equal(hatch.boundaryLoops.length, 2);
function meshArea({vertices, indices}) {
  let area = 0;
  for (let i = 0; i < indices.length; i+=3) {
    const [a,b,c] = indices.slice(i,i+3).map(id => id*2);
    area += Math.abs((vertices[b]-vertices[a])*(vertices[c+1]-vertices[a+1]) -
      (vertices[b+1]-vertices[a+1])*(vertices[c]-vertices[a]))/2;
  }
  return area;
}
assert.equal(meshArea(buildHatch(hatch)), 84);
assert.equal(meshArea(buildHatch({...hatch,hatchStyle:2})), 100);
const definition = {angle:0,base:{x:0,y:1},offset:{x:0,y:4}};
const lines = buildHatch({...hatch,isSolid:false,definitionLines:[definition]}).segments;
const rounded = [...lines].map(n => Math.round(n*1e9)/1e9);
assert.deepEqual(rounded, [0,1,10,1, 0,5,3,5, 7,5,10,5, 0,9,10,9]);
assert.throws(() => buildHatch({...hatch,isSolid:false,definitionLines:[{...definition,offset:{x:0,y:1e-12}}]}), /过于复杂/);
const gradGroups = [[450,1],[460,Math.PI/2],[461,.5],[452,1],[462,.8],[453,2],
  [463,0],[63,1],[421,0],[463,1],[63,3],[470,'INVCYLINDER']];
const gradSource = ringSource.slice();
gradSource.splice(gradSource.findIndex(([code,value])=>code===0 && value==='ENDSEC'),0,...gradGroups);
const gradEntity = hatchParser.parseSync(gradSource.flat().join('\n')).entities[0];
const gradMesh = buildHatch(gradEntity);
assert.equal(meshArea(gradMesh),84);
assert.deepEqual(gradMesh.gradient,{name:'INVCYLINDER',shift:.5,colors:[0,0x00ff00],aspect:1});
for (let i=0;i<gradMesh.vertices.length;i+=2) {
  assert.ok(Math.abs(gradMesh.uv[i]-gradMesh.vertices[i+1]/10)<1e-6);
  assert.ok(Math.abs(gradMesh.uv[i+1]-(1-gradMesh.vertices[i]/10))<1e-6);
}
for (const invalid of [{stops:[]},{name:'CUSTOM'},{angle:Infinity},{shift:-1},{invalidStops:true}]) {
  assert.throws(()=>buildHatch({...hatch,gradient:{...gradEntity.gradient,...invalid}}),/渐变/);
}
const sector = {edges:[{...arc,type:4}, {type:1,start:{x:0,y:10},end:{x:0,y:0}},
  {type:1,start:{x:0,y:0},end:{x:10,y:0}}],isExternal:true};
assert.ok(Math.abs(meshArea(buildHatch({isSolid:true,boundaryLoops:[sector]})) - 25*Math.PI) < .065);
console.log('DXF HATCH parsing, holes, island styles, clipped line patterns and weighted edges: PASS');

const dimensionFile = [
  [0,'SECTION'],[2,'BLOCKS'],[0,'BLOCK'],[2,'*D1'],[10,0],[20,0],[30,0],
  [0,'LINE'],[8,'0'],[10,2],[20,3],[11,12],[21,3],
  [0,'SOLID'],[8,'0'],[10,2],[20,3],[11,4],[21,2],[12,4],[22,4],[13,4],[23,4],
  [0,'ENDBLK'],[0,'ENDSEC'],[0,'SECTION'],[2,'ENTITIES'],[0,'DIMENSION'],
  [2,'*d1'],[10,100],[20,200],[12,7],[22,4],[32,0],[11,4],[21,5],[31,3],[210,0],[220,1],[230,0],
  [0,'ENDSEC'],[0,'EOF'],
];
const parsedDimension=new DxfParser().parseSync(dimensionFile.flat().join('\n'));
const builtDimension=buildDxfDrawing(parsedDimension);
builtDimension.updateMatrixWorld(true);
const dimensionObjects=[];
builtDimension.traverse(n=>{if(n.geometry)dimensionObjects.push(n);});
assert.deepEqual(dimensionObjects.map(n=>n.type),['Line','Mesh']);
const endpoint=new THREE.Vector3().fromBufferAttribute(dimensionObjects[0].geometry.attributes.position,0);
endpoint.applyMatrix4(dimensionObjects[0].matrixWorld);
assert.ok(endpoint.distanceTo(new THREE.Vector3(-9,3,7))<1e-10,'original block coordinates in tilted/translated dimension plane');
assert.deepEqual(builtDimension.userData.previewWarnings,[]);
parsedDimension.entities[0].block='missing';
assert.throws(()=>buildDxfDrawing(parsedDimension),/尺寸标注缺少内嵌绘图块/);
parsedDimension.entities.push({type:'LINE',vertices:[{x:0,y:0},{x:2,y:4}]});
assert.deepEqual(buildDxfDrawing(parsedDimension).userData.previewWarnings,['尺寸标注缺少内嵌绘图块']);
const oldBlocks=[{name:'*D',entities:[1]},{name:'*D',entities:[2]},{name:'Door',entities:[3]}], oldDxf={};
assert.equal(restoreDimensionBlocks(oldDxf,oldBlocks,['*D1','*D2','Wall']),false);
assert.deepEqual(oldBlocks.map(b=>b.name),['*D','*D','Door']);
assert.equal(restoreDimensionBlocks(oldDxf,oldBlocks,['*D5','*D1','Door']),true);
assert.deepEqual(oldDxf.blocks['*D1'].entities,[2]);
assert.deepEqual(dimensionTextRows(String.raw`%%c18 {\H0.7x;\S+0.1^-0.2;}\P\U+00B112`),
  [[{text:'Ø18 '},{top:'+0.1',bottom:'-0.2',separator:'^'}],[{text:'±12'}]]);
assert.deepEqual(dimensionTextRows('%%1292.0000 90%%127',true),[[{text:'Ø2.0000 90°'}]]);
assert.deepEqual(dimensionTextRows('%%1292.0000'),[[{text:'%%1292.0000'}]]);
console.log('CAD dimension pictures, transformed endpoints, filled arrows, tolerances and legacy block identity: PASS');

const attributeParser=new DxfParser();
registerBlockAttributes(attributeParser);
const attributeSource=[
  [0,'SECTION'],[2,'HEADER'],[9,'$ACADVER'],[1,'AC1032'],[0,'ENDSEC'],
  [0,'SECTION'],[2,'ENTITIES'],[0,'INSERT'],[2,'TITLE'],[10,30],[20,8],[66,1],
  [0,'ATTRIB'],[100,'AcDbText'],[10,32],[20,10],[1,'A-101'],[71,2],[72,5],[11,46],[21,10],
  [100,'AcDbAttribute'],[2,'SHEET'],[70,0],[71,1],[72,0],[11,46],[21,10],
  [0,'ATTRIB'],[10,32],[20,12],[1,'First'],[100,'AcDbAttribute'],[2,'NOTES'],[70,1],
  [100,'AcDbXrecord'],[70,0],[101,'Embedded Object'],[10,32],[20,12],[40,1],[71,1],[3,'First\\P'],[1,'Second'],
  [0,'SEQEND'],[0,'ATTRIB'],[2,'UNATTACHED'],[1,'unused'],
  [0,'INSERT'],[2,'TITLE'],[10,60],[20,8],[0,'ATTRIB'],[2,'SHEET'],[1,'A-205'],[10,62],[20,10],
  [0,'SEQEND'],[0,'ATTDEF'],[2,'FORM'],[70,2],[1,'Fixed'],[10,5],[20,2],
  [0,'INSERT'],[2,'TITLE'],[0,'ATTRIB'],[2,'BROKEN'],[1,'missing Y'],[10,12],
  [0,'LINE'],[10,0],[20,0],[11,1],[21,1],[0,'ENDSEC'],[0,'EOF'],
];
const parsedAttributes=attributeParser.parseSync(attributeSource.flat().join('\n')).entities;
assert.deepEqual(parsedAttributes.map(e=>e.type),['INSERT','INSERT','ATTDEF','INSERT','LINE']);
const [firstSheet,notes]=parsedAttributes[0].attributes;
assert.deepEqual([firstSheet.text,firstSheet.generationFlags,firstSheet.halign],['A-101',2,5]);
assert.deepEqual(firstSheet.endPoint,{x:46,y:10});
assert.ok(notes.invisible);
assert.equal(notes.mtext.text,'First\\PSecond');
assert.deepEqual(parsedAttributes[1].attributes.map(e=>[e.tag,e.text]),[['SHEET','A-205']]);
assert.ok(parsedAttributes[2].constant);
assert.match(parsedAttributes[3].attributes[0].attributeWarning,/坐标/);

const gridInsert={type:'INSERT',name:'TITLE',position:{x:3,y:5},xScale:2,rotation:90,columnCount:2,columnSpacing:12,rowCount:2,rowSpacing:7};
const tile={entities:[{type:'LINE',vertices:[{x:0,y:0},{x:1,y:0}]}]};
const gridDrawing=buildDxfDrawing({blocks:{TITLE:tile},entities:[gridInsert]});
gridDrawing.updateMatrixWorld(true);
const gridStarts=[];
gridDrawing.traverse(node=>{
  if (node.isLine) gridStarts.push(new THREE.Vector3().fromBufferAttribute(node.geometry.attributes.position,0)
    .applyMatrix4(node.matrixWorld).toArray().slice(0,2).map(Math.round));
});
assert.deepEqual(gridStarts,[[3,5],[3,17],[-4,5],[-4,17]]);
console.log('CAD title blocks: distinct insert attributes, R2018 flags, multiline values, record boundaries and grid positions: PASS');

// Layouts can store paper entities in BLOCKS or ENTITIES; pre-R13 drawings
// may provide only a paper-space flag. Preserve the scanner's next record.
const layoutParser=new DxfParser();registerCadLayouts(layoutParser);
const legacySource=[
  [0,'SECTION'],[2,'ENTITIES'],
  [0,'LINE'],[10,0],[20,0],[11,2],[21,2],
  [0,'VIEWPORT'],[67,1],[69,5],[10,3], // damaged center (missing Y)
  [0,'LINE'],[67,1],[10,-2],[20,0],[11,4],[21,0],[0,'ENDSEC'],
  [0,'SECTION'],[2,'OBJECTS'],[0,'LAYOUT'],[100,'AcDbLayout'],[1,'\\U+56FE-1'],[71,2],[330,'AB'],[0,'ENDSEC'],[0,'EOF'],
];
const legacyPaper=layoutParser.parseSync(legacySource.flat().join('\n'));
assert.deepEqual(legacyPaper.layouts,[{name:'图-1',owner:'AB',tabOrder:2}]);
const legacyDocument=buildCadDocument(legacyPaper).cadDocument;
assert.deepEqual(legacyDocument.choices.map(page=>page.name),['模型空间','布局 1']);
const legacySheet=legacyDocument.open('sheet-paper');
assert.deepEqual(legacySheet.userData.previewWarnings,['图纸视口的坐标不完整']);
assert.equal(legacySheet.children.length,1);

const testView={type:'VIEWPORT',handle:'1A',center:{x:0,y:0},width:6,height:6,viewHeight:6,id:2,layer:'FRAME'};
const geometryLine=(a,b,layer)=>({type:'LINE',vertices:[{x:a[0],y:a[1]},{x:b[0],y:b[1]}],layer});
const paperExample={
  header:{$TILEMODE:0}, layouts:[{owner:'B0',name:'Front',tabOrder:1},{owner:'C0',name:'Second',tabOrder:2}],
  blocks:{first:{name:'*Paper_Space',ownerHandle:'B0'},second:{name:'*Paper_Space4',ownerHandle:'C0',entities:[geometryLine([0,1],[1,1])]}},
  tables:{layer:{layers:{BLUE:{handle:'25',color:0x0000ff},FRAME:{handle:'26',visible:false}}}},
  entities:[geometryLine([-9,1],[9,1]),geometryLine([-2,-1],[2,-1],'BLUE'),
    {...testView,ownerHandle:'B0',frozenLayerHandles:['25']},
    {...testView,handle:'1B',ownerHandle:'B0',center:{x:10,y:0}},
    {...testView,handle:'1C',ownerHandle:'B0',flags:0x20000}],
};
const firstPage=buildCadDocument(paperExample);
assert.equal(firstPage.cadDocument.id,'sheet-B0');
assert.deepEqual(firstPage.cadDocument.choices.map(p=>p.name),['模型空间','Front','Second']);
assert.equal(firstPage.cadDocument.open('sheet-C0').children.length,1);
assert.equal(firstPage.getObjectByName('VIEWPORT 1A').children.length,1);
assert.equal(firstPage.getObjectByName('VIEWPORT 1B').children.length,2);
assert.equal(firstPage.getObjectByName('VIEWPORT 1C'),undefined);
const clippedLine=firstPage.getObjectByName('VIEWPORT 1A').children[0];
assert.deepEqual([...clippedLine.geometry.attributes.position.array],[-3,1,0,3,1,0]);

const modelItems=[geometryLine([-5,1],[5,1]),{type:'POINT',position:{x:0,y:1}},{type:'POINT',position:{x:2,y:1}}];
const clippedSource=buildDxfDrawing({entities:modelItems});
// The textured quad covers the whole mask. Both its UVs and its visible area
// must survive triangulation, including the gap between the arms.
const face=new THREE.PlaneGeometry(10,10);
clippedSource.add(new THREE.Mesh(face,new THREE.MeshBasicMaterial()));
const concaveMask=[[-3,-3],[3,-3],[3,3],[1,3],[1,0],[-1,0],[-1,3],[-3,3]].map(([x,y])=>new THREE.Vector2(x,y));
for(const mask of [concaveMask,[...concaveMask].reverse()]){
  const cut=projectPaperViewport(clippedSource,testView,mask,{vertices:0,work:0});
  assert.deepEqual([...cut.children[0].geometry.attributes.position.array],[-3,1,0,-1,1,0,1,1,0,3,1,0]);
  assert.deepEqual(cut.children.filter(o=>o.isPoints).map(o=>o.geometry.attributes.position.getX(0)),[2]);
  const {position,uv}=cut.children.find(o=>o.isMesh).geometry.attributes;
  let area=0;
  for(let i=0;i<position.count;i++){
    assert.ok(Math.abs(uv.getX(i)-(position.getX(i)+5)/10)<1e-6);
    assert.ok(Math.abs(uv.getY(i)-(position.getY(i)+5)/10)<1e-6);
    if(i%3===0){
      const p=[i,i+1,i+2].map(j=>new THREE.Vector2(position.getX(j),position.getY(j)));
      area+=Math.abs(THREE.ShapeUtils.area(p));
    }
  }
  assert.ok(Math.abs(area-30)<1e-6);
}
const angled=viewportProjection({...testView,direction:{x:1,y:1,z:1}});
const axis=new THREE.Vector3(1,0,0).applyMatrix4(angled);
assert.ok(Math.abs(axis.x+1/Math.sqrt(2))<1e-10 && Math.abs(axis.y+1/Math.sqrt(6))<1e-10);
assert.throws(()=>viewportProjection({...testView,flags:1}),/透视/);
const pv={...testView,flags:1,direction:{z:10},lensLength:42*10/Math.hypot(6,6)};
const cameraProjection=viewportProjection(pv);
assert.ok(Math.abs(new THREE.Vector3(1,0,5).applyMatrix4(cameraProjection).x-2)<1e-6);
assert.ok(Math.abs(new THREE.Vector3(1,0,-10).applyMatrix4(cameraProjection).x-.5)<1e-6);
const eyeCrossing=new THREE.Group();
function points3(...coords){return new THREE.BufferGeometry().setFromPoints(coords.map(p=>new THREE.Vector3(...p)));}
eyeCrossing.add(new THREE.LineSegments(points3([1,0,0],[1,0,11], [0,1,11],[0,0,12]), new THREE.LineBasicMaterial()));
eyeCrossing.add(new THREE.Points(points3([1,0,5], [0,0,10], [0,0,15],[4,0,-10]), new THREE.PointsMaterial()));
eyeCrossing.add(new THREE.Mesh(points3([-1,-1,0],[1,-1,0],[0,2,11]),new THREE.MeshBasicMaterial()));
const projected=projectPaperViewport(eyeCrossing,pv,null,{vertices:0,work:0});
assert.deepEqual([...projected.children[0].geometry.attributes.position.array],[1,0,0,3,0,0]);
assert.deepEqual([...projected.children[1].geometry.attributes.position.array],[2,0,0,2,0,0]);
assert.ok(projected.children[2].geometry.attributes.position.array.every(n=>Number.isFinite(n)&&Math.abs(n)<=3));
const cutPV=projectPaperViewport(eyeCrossing,{...pv,flags:19,frontClip:5},null,{vertices:0,work:0});
assert.deepEqual([...cutPV.children[0].geometry.attributes.position.array],[1,0,0,2,0,0]);
assert.throws(()=>viewportProjection({...pv,lensLength:-1}),/焦距/);
console.log('Perspective sheets: focal length, eye-plane crossing, front clip, points and meshes PASS');
console.log('CAD layouts: paper ownership, Unicode names, damaged views, per-view layer overrides, clipped lines, points, UVs and oblique projection: PASS');

// Keep the in-plane portion of a tilted textured face and a crossing 3D line.
const sliceInput=new THREE.Group();
const slopeMesh=new THREE.PlaneGeometry(4,4);
const slopePos=slopeMesh.attributes.position;
for (let i=0;i<slopePos.count;i++) slopePos.setZ(i,slopePos.getY(i));
sliceInput.add(new THREE.Mesh(slopeMesh,new THREE.MeshBasicMaterial()));
const segment3d=new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(-2,0,-2),new THREE.Vector3(2,0,2)]);
sliceInput.add(new THREE.Line(segment3d,new THREE.LineBasicMaterial()));
sliceInput.position.set(20,30,5);
const slab={...testView,target:{x:20,y:30,z:5},width:12,height:12,viewHeight:6,flags:6,backClip:-1,frontClip:.5};
const clippedDepth=projectPaperViewport(sliceInput,slab,null,{vertices:0,work:0});
assert.deepEqual([...clippedDepth.children[1].geometry.attributes.position.array],[-2,0,0,1,0,0]);
const sliceAttributes=clippedDepth.children[0].geometry.attributes;
let bottom=Infinity,top=-Infinity;
for (let i=0;i<sliceAttributes.position.count;i++) {
  const py=sliceAttributes.position.getY(i);bottom=Math.min(bottom,py);top=Math.max(top,py);
  assert.ok(Math.abs(sliceAttributes.uv.getY(i)-(py/2+2)/4)<1e-6);
}
assert.deepEqual([bottom,top],[-2,1]);
assert.throws(()=>projectPaperViewport(sliceInput,{...slab,backClip:1},null,{vertices:0,work:0}),/裁剪面距离/);
console.log('CAD depth clipping: target offset, paper scale, line intersections and interpolated UVs: PASS');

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
