import * as THREE from './vendor/three/three.module.js';

export function checkModelArchive(buffer) {
  const data = new DataView(buffer);
  if (data.byteLength < 4 || data.getUint32(0, true) !== 0x04034b50) return;
  let end = -1;
  for (let at = data.byteLength - 22; at >= Math.max(0, data.byteLength - 65557); at--) {
    if (data.getUint32(at, true) === 0x06054b50) { end = at; break; }
  }
  if (end < 0) throw new Error('模型压缩包不完整');
  const count = data.getUint16(end + 10, true);
  let at = data.getUint32(end + 16, true), total = 0;
  if (count > 10000) throw new Error('模型压缩包包含过多文件');
  for (let i = 0; i < count; i++) {
    if (at + 46 > end || data.getUint32(at, true) !== 0x02014b50) throw new Error('模型压缩目录无效');
    total += data.getUint32(at + 24, true);
    if (total > 160 * 1024 * 1024) throw new Error('模型解压后超过 160 MB，请先简化');
    at += 46 + data.getUint16(at + 28, true) + data.getUint16(at + 30, true) + data.getUint16(at + 32, true);
  }
}

function geometryObject(geometry, points = false) {
  const vertexColors = geometry.hasAttribute('color');
  if (points) return new THREE.Points(geometry, new THREE.PointsMaterial({
    color:vertexColors ? 0xffffff : 0x9bbcff, vertexColors, size:3, sizeAttenuation:false,
  }));
  if (!geometry.hasAttribute('normal')) geometry.computeVertexNormals();
  return new THREE.Mesh(geometry, new THREE.MeshStandardMaterial({
    color:vertexColors ? 0xffffff : 0x8fa7c8, vertexColors, side:THREE.DoubleSide,
  }));
}

export async function parseExtendedModel(payload, format, manager, signal) {
  const text = () => new TextDecoder().decode(payload);
  if (['step','stp','iges','igs','brep','brp','ifc','dxf'].includes(format)) {
    const {parseCad} = await import('./cad-models.js?v=1');
    return parseCad(payload,format,signal);
  }
  if (format === '3dm') {
    if(payload.byteLength>40*1024*1024)throw new Error('3DM 交互预览限制为 40 MB，请先简化');
    const {Rhino3dmLoader} = await import('./vendor/three/3DMLoader.js');
    const loader = new Rhino3dmLoader(manager).setLibraryPath('/assets/vendor/cad/rhino3dm/').setWorkerLimit(1);
    let timer, abort;
    try {
      return await new Promise((resolve,reject)=>{
        abort=()=>{loader.dispose();reject(new Error('预览已关闭'))};
        if(signal?.aborted){abort();return;}
        signal?.addEventListener('abort',abort,{once:true});
        timer=setTimeout(()=>{loader.dispose();reject(new Error('3DM 解析超过 60 秒，请先简化'))},60000);
        loader.parse(payload,model=>{if(loader.warnings.length)model.userData.previewWarnings=['部分 3DM 内容无法显示：'+loader.warnings.map(w=>w.message||String(w)).slice(0,3).join('；')];resolve(model)},reject);
      });
    } finally {clearTimeout(timer);signal?.removeEventListener('abort',abort);loader.dispose();}
  }
  if (format === 'ply') {
    const {PLYLoader} = await import('./vendor/three/PLYLoader.js');
    const header = new TextDecoder().decode(new Uint8Array(payload, 0, Math.min(payload.byteLength, 65536))).split('end_header')[0];
    const faces = Number(header.match(/element\s+face\s+(\d+)/)?.[1] || 0);
    return geometryObject(new PLYLoader(manager).parse(payload), !faces);
  }
  if (format === 'pcd') {
    const {PCDLoader} = await import('./vendor/three/PCDLoader.js');
    const model = new PCDLoader(manager).parse(payload);
    model.material.size = 3; model.material.sizeAttenuation = false;
    return model;
  }
  if (format === 'xyz') {
    const {XYZLoader} = await import('./vendor/three/XYZLoader.js');
    return geometryObject(new XYZLoader(manager).parse(text()), true);
  }
  if (format === 'vtk' || format === 'vtp') {
    const {VTKLoader} = await import('./vendor/three/VTKLoader.js');
    const geometry = new VTKLoader(manager).parse(payload);
    return geometryObject(geometry, !geometry.index?.count);
  }
  if (format === 'amf') {
    const {AMFLoader} = await import('./vendor/three/AMFLoader.js');
    return new AMFLoader(manager).parse(payload);
  }
  if (format === 'dae') {
    const {ColladaLoader} = await import('./vendor/three/ColladaLoader.js');
    return new ColladaLoader(manager).parse(text(), '').scene;
  }
  if (format === 'mtl') {
    const {MTLLoader} = await import('./vendor/three/MTLLoader.js');
    const materials = new MTLLoader(manager).parse(text(), '');
    const names = Object.keys(materials.materialsInfo);
    if (names.length > 64) throw new Error('材质预览一次最多显示 64 个材质');
    const group = new THREE.Group();
    const columns = Math.ceil(Math.sqrt(names.length));
    for (const [index, name] of names.entries()) {
      const mesh = new THREE.Mesh(new THREE.SphereGeometry(.42, 24, 16), materials.create(name));
      mesh.name = name; mesh.position.set(index % columns, -Math.floor(index / columns), 0);
      group.add(mesh);
    }
    return group;
  }
  if (['usd', 'usda', 'usdz'].includes(format)) {
    const {USDLoader} = await import('./vendor/three/USDLoader.js');
    const prefix = new TextDecoder().decode(new Uint8Array(payload, 0, Math.min(16, payload.byteLength)));
    if (prefix.startsWith('PXR-USDC')) throw new Error('此 USD 使用二进制 USDC，请先导出为 GLB 或 USDA');
    return new USDLoader(manager).parse(prefix.startsWith('#usda') ? text() : payload);
  }
  return null;
}

export function validateModel(model) {
  let vertices = 0;
  model.traverse(object => {
    const positions = object.geometry?.getAttribute('position');
    if (!positions) return;
    vertices += positions.count;
    if (vertices > 2000000) throw new Error('模型超过 200 万顶点，请先简化后预览');
    for (let i = 0; i < positions.count; i++) {
      if (![positions.getX(i), positions.getY(i), positions.getZ(i)].every(Number.isFinite)) throw new Error('模型包含无效坐标');
    }
    if (object.isMesh && !object.geometry.hasAttribute('normal')) object.geometry.computeVertexNormals();
  });
  if (!vertices) throw new Error('文件中没有可预览的点或网格');
  const bounds = new THREE.Box3().setFromObject(model);
  if (![...bounds.min.toArray(), ...bounds.max.toArray()].every(Number.isFinite)) throw new Error('模型范围无效');
  return vertices;
}
