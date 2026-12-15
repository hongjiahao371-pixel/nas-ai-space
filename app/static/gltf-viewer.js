// GLB / glTF 预览：基于 vendor 目录下的 three.js（r180），完全本地渲染，不依赖任何外部资源
import * as THREE from './vendor/three/three.module.js';
import { DRACOLoader } from './vendor/three/DRACOLoader.js';
import { GLTFLoader } from './vendor/three/GLTFLoader.js';
import { bindModelClips } from './model-clips.js?v=1';
import { RoomEnvironment } from './vendor/three/RoomEnvironment.js';
import { parseExtendedModel, validateModel, checkModelArchive } from './model-formats.js?v=12';
import { bindPreviewControls, bindModelGestures } from './model-preview-controls.js?v=2';

const MAX_MODEL_BYTES = 80 * 1024 * 1024;

export async function mountGltfViewer(canvas, url, fileName) {
  const response = await fetch(url);
  if (!response.ok) throw new Error('模型文件读取失败');
  if (Number(response.headers.get('content-length') || 0) > MAX_MODEL_BYTES) {
    throw new Error('浏览器预览暂时限制为 80 MB 以内的模型');
  }
  const buffer = await response.arrayBuffer();
  if (buffer.byteLength > MAX_MODEL_BYTES) throw new Error('浏览器预览暂时限制为 80 MB 以内的模型');
  checkModelArchive(buffer);
  const payload = /\.gltf$/i.test(fileName) ? new TextDecoder().decode(buffer) : buffer;
  const manager = new THREE.LoadingManager();
  const format = String(fileName).split('.').pop().toLowerCase();
  manager.setURLModifier(path => {
    if (/^(data:|blob:)/i.test(path)) return path;
    if (format === '3dm' && /^\/assets\/vendor\/cad\/rhino3dm\/rhino3dm\.(js|wasm)$/.test(path)) return path;
    if (['fbx', '3ds', 'dae', 'mtl'].includes(format)) {
      return 'data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7';
    }
    throw new Error('预览只读取模型内嵌的贴图和数据');
  });
  const controller = new AbortController();
  const parsingObserver = new MutationObserver(()=>{if(!canvas.isConnected)controller.abort()});
  parsingObserver.observe(document.body,{subtree:true,childList:true});
  let model;
  try {model = await parseExtendedModel(buffer, format, manager, controller.signal);}
  finally {parsingObserver.disconnect();}
  if (model) {
    // Format-specific loaders share the same controls, limits and disposal.
  } else if (format === 'stl') {
    const { STLLoader } = await import('./vendor/three/STLLoader.js');
    const geometry = new STLLoader(manager).parse(payload);
    model = new THREE.Mesh(geometry, new THREE.MeshStandardMaterial({color: 0x8fa7c8, vertexColors: geometry.hasAttribute('color')}));
  } else if (format === 'fbx') {
    const { FBXLoader } = await import('./vendor/three/FBXLoader.js');
    model = new FBXLoader(manager).parse(payload, '');
  } else if (format === '3mf') {
    const { ThreeMFLoader } = await import('./vendor/three/3MFLoader.js');
    model = new ThreeMFLoader(manager).parse(payload);
  } else if (format === '3ds') {
    const { TDSLoader } = await import('./vendor/three/TDSLoader.js');
    model = new TDSLoader(manager).parse(payload, '');
  } else {
    const loader = new GLTFLoader(manager);
    const draco = new DRACOLoader().setDecoderPath('/assets/vendor/three/draco/').setDecoderConfig({type:'wasm'}).setWorkerLimit(1);
    loader.setDRACOLoader(draco);
    try {
      const gltf = await new Promise((resolve, reject) => loader.parse(payload, '', resolve, reject));
      model = gltf.scene || gltf.scenes?.[0];
      if (model) model.animations = gltf.animations;
    } catch (error) {
      throw new Error(`glTF 解析失败：${error?.message || error}（含外部 .bin/贴图的 .gltf 请先转为 GLB）`);
    } finally { draco.dispose(); }
  }
  if (!model) throw new Error('模型中没有可显示的场景');
  function validatePage(page) {
    if (!page.cadDocument || page.children.length) validateModel(page);
  }
  validatePage(model);
  const host=canvas.parentElement;
  const notice=document.createElement('span');
  notice.className='model-format-notice';
  notice.setAttribute('role','status');
  function showNotice(messages) {
    if(messages?.length){notice.textContent=messages.join('；');host.append(notice);}
    else notice.remove();
  }
  showNotice(model.userData.previewWarnings);
  const pointMaterials=new Set(), materials=new Set();
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  const scene = new THREE.Scene();
  scene.background = new THREE.Color(0x06090e);
  // RoomEnvironment 提供基础环境反射，避免金属材质发黑
  const pmrem = new THREE.PMREMGenerator(renderer);
  const environment = pmrem.fromScene(new RoomEnvironment(), 0.04);
  scene.environment = environment.texture;
  const ambient = new THREE.HemisphereLight(0xffffff, 0x30364a, 1.1);
  scene.add(ambient);
  const keyLight = new THREE.DirectionalLight(0xffffff, 1.6);
  keyLight.position.set(3, 5, 4);
  scene.add(keyLight);
  scene.add(model);

  // 与 OBJ/PLY 预览一致：先归一化到以包围盒中心为原点的视角
  const center=new THREE.Vector3(),size=new THREE.Vector3(),target=new THREE.Vector3();
  const camera=new THREE.PerspectiveCamera(45,1,.01,100);
  const drawing=format==='dxf' || format==='dwg';
  const controls=host.querySelector('.model-preview-controls');
  const overlays=[controls,host.querySelector('.model-review-help'),notice].filter(Boolean);
  let base,plan,theta,phi,radius,fitPlan;
  function frameModel() {
    const bounds=new THREE.Box3().setFromObject(model);
    bounds.getCenter(center);bounds.getSize(size);
    base=Math.max(size.x,size.y,size.z)||1;
    plan=drawing && size.z<=Math.max(size.x,size.y)*1e-8;
    target.copy(center);theta=plan?0:.6;phi=plan?Math.PI/2:1.15;radius=base*(model.animations?.length ? 2.8 : 2.2);fitPlan=plan;
    camera.near=base/100;camera.far=base*100;camera.updateProjectionMatrix();
  }
  frameModel();

  const draw = () => {
    const ratio = Math.min(window.devicePixelRatio || 1, 2);
    const width = Math.max(1, Math.round(canvas.clientWidth * ratio));
    const height = Math.max(1, Math.round(canvas.clientHeight * ratio));
    if (canvas.width !== width || canvas.height !== height || camera.aspect !== width / height) {
      renderer.setSize(width, height, false);
      camera.aspect = width / height;
      camera.updateProjectionMatrix();
    }
    if (fitPlan) {
      const rect = canvas.getBoundingClientRect();
      let margin = 0;
      for (const overlay of overlays) {
        if (!overlay.offsetHeight) continue;
        const box = overlay.getBoundingClientRect();
        const edgeDistance = Math.min(box.bottom - rect.top, rect.bottom - box.top);
        margin = Math.max(margin, edgeDistance + 6);
      }
      const usableHeight = Math.max(0.35, 1 - 2 * margin / Math.max(1, rect.height));
      radius = Math.max(1.12 * size.x / camera.aspect, size.y / usableHeight) / (2 * Math.tan(Math.PI / 8));
    }
    phi = Math.max(0.05, Math.min(Math.PI - 0.05, phi));
    radius = Math.max(base * 0.4, Math.min(base * 12, radius));
    camera.position.set(
      target.x + radius * Math.sin(phi) * Math.sin(theta),
      target.y + radius * Math.cos(phi),
      target.z + radius * Math.sin(phi) * Math.cos(theta),
    );
    camera.lookAt(target);
    renderer.render(scene, camera);
  };

  const right = new THREE.Vector3(), up = new THREE.Vector3();
  const gestures = bindModelGestures(canvas, (dx, dy) => {
    fitPlan = false;
    theta -= dx * 0.01;
    phi += dy * 0.01;
    draw();
  }, (dx, dy, zoom, anchor) => {
    fitPlan = false;
    const previous = radius;
    radius = Math.max(base * 0.4, Math.min(base * 12, radius / zoom));
    // A screen pixel spans this much of the camera's target plane at unit distance.
    const pixel = 2 * Math.tan(THREE.MathUtils.degToRad(camera.fov / 2)) / canvas.clientHeight;
    right.setFromMatrixColumn(camera.matrix, 0);
    up.setFromMatrixColumn(camera.matrix, 1);
    target.addScaledVector(right, pixel * (anchor.x * (previous - radius) - dx * radius));
    target.addScaledVector(up, pixel * (dy * radius - anchor.y * (previous - radius)));
    draw();
  });
  function wheel(event) {
    event.preventDefault();
    fitPlan = false;
    radius += event.deltaY * 0.003 * base;
    draw();
  }
  canvas.addEventListener('wheel', wheel, {passive: false});
  const observer = new ResizeObserver(draw);
  observer.observe(canvas);
  draw();
  const disposeControls = bindPreviewControls(canvas, (wire, intensity) => {
    materials.forEach(material => { material.wireframe = wire; });
    ambient.intensity = 1.1 * intensity;
    scene.environmentIntensity = intensity;
    draw();
  }, amount => {
    if (!gestures.active) { fitPlan = false; theta -= amount; draw(); }
  });

  const reset = canvas.parentElement?.querySelector('[data-model-reset]');
  function resetDrawing() {
    const rotateButton = canvas.parentElement.querySelector('[data-model-rotate]');
    if (rotateButton?.getAttribute('aria-pressed') === 'true') rotateButton.click();
    target.copy(center);
    theta = plan ? 0 : 0.6;
    phi = plan ? Math.PI / 2 : 1.15;
    radius = base * 2.2;
    fitPlan = plan;
    draw();
  }
  if (drawing && reset) {
    reset.hidden = false;
    reset.addEventListener('click', resetDrawing);
  }

  const pointControl = canvas.parentElement?.querySelector('[data-model-points]');
  const pointChange = () => { selectedPointSize=Number(pointControl.value);pointMaterials.forEach(material => { material.size = selectedPointSize; material.sizeAttenuation = false; }); draw(); };
  let selectedPointSize;
  function configureMaterials() {
    pointMaterials.clear();materials.clear();
    model.traverse(object=>{
      if(object.isPoints) pointMaterials.add(object.material);
      for(const material of [object.material].flat()) {
        if(!object.userData.cadLabel && material && 'wireframe' in material) materials.add(material);
      }
    });
    if(!pointControl) return;
    pointControl.parentElement.hidden=!pointMaterials.size;
    const wire=controls.querySelector('[data-model-wire]'),light=controls.querySelector('[data-model-light]');
    if(pointMaterials.size || drawing){
      wire.parentElement.hidden=!materials.size;
      light.parentElement.hidden=![...materials].some(m=>!m.isMeshBasicMaterial);
    }
    for(const m of materials) m.wireframe=wire.checked;
    if(selectedPointSize!==undefined) for(const m of pointMaterials){m.size=selectedPointSize;m.sizeAttenuation=false;}
  }
  pointControl?.addEventListener('input',pointChange);
  configureMaterials();
  const disposeClips=bindModelClips(model, controls, draw);
  const picker=controls?.querySelector('[data-cad-layout]');
  function changeLayout() {
    const previous=model;
    let next;
    try {
      next=previous.cadDocument.open(picker.value);
      validatePage(next);
    } catch(error) {
      if(next) releaseObjects(next);
      picker.value=previous.cadDocument.id;
      showNotice([...(previous.userData.previewWarnings||[]),error.message]);
      return;
    }
    scene.remove(previous);model=next;scene.add(next);
    showNotice(model.userData.previewWarnings);
    configureMaterials();frameModel();resetDrawing();releaseObjects(previous);
  }
  if(picker && model.cadDocument?.choices.length>1){
    picker.replaceChildren(...model.cadDocument.choices.map(c=>new Option(c.name,c.id)));
    picker.value=model.cadDocument.id;picker.parentElement.hidden=false;
    picker.addEventListener('change',changeLayout);
  }
  if (fitPlan) draw();

  // 返回释放函数：关弹窗 / 切换版本前必须调用。
  // 浏览器 WebGL 上下文数量有限，detached canvas 不主动丢上下文会一直占着名额直至黑屏
  let disposed = false;
  return () => {
    if (disposed) return;
    disposed = true;
    canvas.removeEventListener('wheel', wheel);
    gestures.dispose();
    disposeClips();
    disposeControls();
    reset?.removeEventListener('click', resetDrawing);
    observer.disconnect();
    pointControl?.removeEventListener('input', pointChange);
    picker?.removeEventListener('change',changeLayout);
    if(picker) picker.parentElement.hidden=true;
    notice.remove();
    releaseObjects(model);
    environment.dispose();
    pmrem.dispose();
    renderer.dispose();
    renderer.forceContextLoss();
  };
}

function releaseObjects(objectRoot) {
  const geometries = new Set(), allMaterials = new Set(), textures = new Set();
  objectRoot.traverse(object => {
    if (object.geometry) geometries.add(object.geometry);
    for (const material of [object.material].flat()) if (material) {
      allMaterials.add(material);
      for (const value of Object.values(material)) if (value?.isTexture) textures.add(value);
    }
  });
  geometries.forEach(item => item.dispose()); textures.forEach(item => item.dispose()); allMaterials.forEach(item => item.dispose());
  for (const url of objectRoot.userData.previewObjectURLs || []) URL.revokeObjectURL(url);
}
