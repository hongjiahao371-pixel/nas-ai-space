// GLB / glTF 预览：基于 vendor 目录下的 three.js（r180），完全本地渲染，不依赖任何外部资源
import * as THREE from './vendor/three/three.module.js';
import { DRACOLoader } from './vendor/three/DRACOLoader.js';
import { GLTFLoader } from './vendor/three/GLTFLoader.js';
import { RoomEnvironment } from './vendor/three/RoomEnvironment.js';
import { parseExtendedModel, validateModel, checkModelArchive } from './model-formats.js?v=6';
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
    } catch (error) {
      throw new Error(`glTF 解析失败：${error?.message || error}（含外部 .bin/贴图的 .gltf 请先转为 GLB）`);
    } finally { draco.dispose(); }
  }
  if (!model) throw new Error('模型中没有可显示的场景');
  validateModel(model);
  if(model.userData.previewWarnings?.length) {
    const note=document.createElement('span');note.className='model-format-notice';
    note.textContent=model.userData.previewWarnings.join('；');canvas.parentElement.append(note);
  }

  const pointMaterials = new Set();
  model.traverse(object => { if (object.isPoints) pointMaterials.add(object.material); });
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
  const bounds = new THREE.Box3().setFromObject(model);
  const center = bounds.getCenter(new THREE.Vector3());
  const size = bounds.getSize(new THREE.Vector3());
  const base = Math.max(size.x, size.y, size.z) || 1;
  const camera = new THREE.PerspectiveCamera(45, 1, base / 100, base * 100);
  const target = center.clone();
  const drawing = format === 'dxf' || format === 'dwg';
  const plan = drawing && size.z <= Math.max(size.x, size.y) * 1e-8;
  const overlays = plan ? canvas.parentElement.querySelectorAll('.model-preview-controls, .model-review-help, .model-format-notice') : [];
  let theta = plan ? 0 : 0.6;
  let phi = plan ? Math.PI / 2 : 1.15;
  let radius = base * 2.2;
  let fitPlan = plan;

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
  const materials = new Set();
  model.traverse(object => {
    for (const material of [object.material].flat()) {
      if (!object.userData.cadLabel && material && 'wireframe' in material) materials.add(material);
    }
  });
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
  const pointChange = () => { pointMaterials.forEach(material => { material.size = Number(pointControl.value); material.sizeAttenuation = false; }); draw(); };
  if (pointControl) {
    pointControl.parentElement.hidden = !pointMaterials.size;
    pointControl.addEventListener('input', pointChange);
    if (pointMaterials.size || drawing) {
      canvas.parentElement.querySelector('[data-model-wire]').parentElement.hidden = !materials.size;
      canvas.parentElement.querySelector('[data-model-light]').parentElement.hidden =
        ![...materials].some(material => !material.isMeshBasicMaterial);
    }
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
    disposeControls();
    reset?.removeEventListener('click', resetDrawing);
    observer.disconnect();
    pointControl?.removeEventListener('input', pointChange);
    const geometries = new Set(), allMaterials = new Set(), textures = new Set();
    model.traverse(object => {
      if (object.geometry) geometries.add(object.geometry);
      for (const material of [object.material].flat()) if (material) {
        allMaterials.add(material);
        for (const value of Object.values(material)) if (value?.isTexture) textures.add(value);
      }
    });
    geometries.forEach(item => item.dispose()); textures.forEach(item => item.dispose()); allMaterials.forEach(item => item.dispose());
    for (const url of model.userData.previewObjectURLs || []) URL.revokeObjectURL(url);
    environment.dispose();
    pmrem.dispose();
    renderer.dispose();
    renderer.forceContextLoss();
  };
}
