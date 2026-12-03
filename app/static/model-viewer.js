import { bindPreviewControls } from './model-preview-controls.js?v=1';
import { decodeModelText, parseObj, prepareGeometry } from './obj-geometry.js?v=1';

function parsePly(text) {
  const lines = text.split(/\r?\n/);
  if (lines[0]?.trim() !== 'ply') throw new Error('不是有效的 PLY 文件');
  const end = lines.findIndex(line => line.trim() === 'end_header');
  if (end < 0 || !lines.slice(0, end).some(line => line.trim() === 'format ascii 1.0')) {
    throw new Error('当前支持 ASCII PLY 预览');
  }
  let vertexCount = 0;
  let faceCount = 0;
  for (const line of lines.slice(0, end)) {
    const parts = line.trim().split(/\s+/);
    if (parts[0] === 'element' && parts[1] === 'vertex') vertexCount = Number(parts[2]) || 0;
    if (parts[0] === 'element' && parts[1] === 'face') faceCount = Number(parts[2]) || 0;
  }
  const vertices = lines.slice(end + 1, end + 1 + vertexCount).map(line => (
    line.trim().split(/\s+/).slice(0, 3).map(Number)
  ));
  const triangles = [];
  for (const line of lines.slice(end + 1 + vertexCount, end + 1 + vertexCount + faceCount)) {
    const values = line.trim().split(/\s+/).map(Number);
    const indices = values.slice(1, 1 + values[0]).filter(index => vertices[index]);
    for (let index = 1; index + 1 < indices.length; index += 1) {
      triangles.push(indices[0], indices[index], indices[index + 1]);
    }
  }
  return {vertices, triangles};
}

function shader(gl, type, source) {
  const value = gl.createShader(type);
  gl.shaderSource(value, source);
  gl.compileShader(value);
  if (!gl.getShaderParameter(value, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(value));
  return value;
}

function program(gl) {
  const value = gl.createProgram();
  gl.attachShader(value, shader(gl, gl.VERTEX_SHADER, `
    attribute vec3 position;
    attribute vec3 normal;
    attribute vec3 color;
    uniform float pointSize;
    uniform vec2 pan;
    uniform bool lit;
    uniform mat4 transform;
    uniform mat4 rotation;
    uniform float ambient;
    varying vec3 lighting;
    void main() {
      vec3 n = normalize((rotation * vec4(normal, 0.0)).xyz);
      vec3 key = normalize(vec3(0.45, 0.8, 0.6));
      float diffuse = max(dot(n, key), 0.0);
      lighting = lit ? color * (vec3(0.23 * ambient) + vec3(0.72, 0.76, 1.0) * diffuse) : color;
      gl_Position = transform * vec4(position, 1.0);
      gl_Position.xy += pan * gl_Position.w;
      gl_PointSize = pointSize;
    }
  `));
  gl.attachShader(value, shader(gl, gl.FRAGMENT_SHADER, `
    precision mediump float;
    varying vec3 lighting;
    void main() {
      gl_FragColor = vec4(lighting, 1.0);
    }
  `));
  gl.linkProgram(value);
  if (!gl.getProgramParameter(value, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(value));
  return value;
}

function multiply(left, right) {
  const result = new Float32Array(16);
  for (let column = 0; column < 4; column += 1) {
    for (let row = 0; row < 4; row += 1) {
      result[column * 4 + row] = [0, 1, 2, 3].reduce((sum, index) => (
        sum + left[index * 4 + row] * right[column * 4 + index]
      ), 0);
    }
  }
  return result;
}

function rotation(x, y) {
  const cosX = Math.cos(x);
  const sinX = Math.sin(x);
  const cosY = Math.cos(y);
  const sinY = Math.sin(y);
  return multiply(
    new Float32Array([cosY, 0, -sinY, 0, 0, 1, 0, 0, sinY, 0, cosY, 0, 0, 0, 0, 1]),
    new Float32Array([1, 0, 0, 0, 0, cosX, sinX, 0, 0, -sinX, cosX, 0, 0, 0, 0, 1]),
  );
}

function projection(aspect, distance) {
  const near = 0.1;
  const far = 100;
  const value = 1 / Math.tan(Math.PI / 8);
  const perspective = new Float32Array([
    value / aspect, 0, 0, 0,
    0, value, 0, 0,
    0, 0, (far + near) / (near - far), -1,
    0, 0, 2 * far * near / (near - far), 0,
  ]);
  const translate = new Float32Array([
    1, 0, 0, 0,
    0, 1, 0, 0,
    0, 0, 1, 0,
    0, 0, -distance, 1,
  ]);
  return multiply(perspective, translate);
}

export async function mountModelViewer(canvas, url, fileName) {
  const response = await fetch(url);
  if (!response.ok) throw new Error('模型文件读取失败');
  if (Number(response.headers.get('content-length') || 0) > 80 * 1024 * 1024) {
    throw new Error('浏览器预览暂时限制为 80 MB 以内的模型');
  }
  const text = decodeModelText(await response.arrayBuffer());
  const primitives = /\.ply$/i.test(fileName) ? parsePly(text) : parseObj(text);
  const geometry = prepareGeometry(primitives);
  if (primitives.hasFreeform) {
    const note = document.createElement('span');
    note.className = 'model-format-notice';
    note.textContent = '仅显示已有网格、折线和点。自由曲线与曲面请先在建模软件中转换。';
    canvas.parentElement?.append(note);
  }
  const gl = canvas.getContext('webgl', { antialias: true, alpha: false });
  if (!gl) throw new Error('当前浏览器不支持 WebGL');
  const pipeline = program(gl);
  const buffers = [];
  function upload(values) {
    const buffer = gl.createBuffer();
    buffers.push(buffer);
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
    gl.bufferData(gl.ARRAY_BUFFER, values, gl.STATIC_DRAW);
    return buffer;
  }
  const attributes = ['position', 'normal', 'color'].map(name => gl.getAttribLocation(pipeline, name));
  function uploadBatch(batch) {
    if (!batch.positions.length) return null;
    return {
      count: batch.positions.length / 3,
      buffers: [batch.positions, batch.normals, batch.colors].map(values => values ? upload(values) : null),
    };
  }
  function renderBatch(batch, mode, lit) {
    if (!batch) return;
    batch.buffers.forEach((buffer, index) => {
      const location = attributes[index];
      if (buffer) {
        gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
        gl.enableVertexAttribArray(location);
        gl.vertexAttribPointer(location, 3, gl.FLOAT, false, 0, 0);
      } else {
        gl.disableVertexAttribArray(location);
        if (index === 1) gl.vertexAttrib3f(location, 0, 0, 1);
        else gl.vertexAttrib3f(location, 0.48, 0.56, 0.96);
      }
    });
    gl.uniform1i(gl.getUniformLocation(pipeline, 'lit'), lit);
    gl.drawArrays(mode, 0, batch.count);
  }
  function makeWire(values) {
    const edges = new Float32Array(values.length * 2);
    for (let index = 0; index < values.length; index += 9) {
      let offset = index * 2;
      for (const point of [0, 1, 1, 2, 2, 0]) {
        const source = index + point * 3;
        edges[offset++] = values[source];
        edges[offset++] = values[source + 1];
        edges[offset++] = values[source + 2];
      }
    }
    return edges;
  }
  gl.useProgram(pipeline);
  const surface = uploadBatch(geometry.surface);
  const lines = uploadBatch(geometry.lines);
  const points = uploadBatch(geometry.points);
  gl.enable(gl.DEPTH_TEST);
  gl.depthFunc(gl.LEQUAL);
  let pointSize = 3;
  let panX = 0, panY = 0;
  let angleX = -0.25;
  let angleY = 0.55;
  let distance = 4.5;
  let drag = null;
  let ambient = 1;
  let wire = false;
  let wireMesh = null;
  const draw = () => {
    const ratio = Math.min(window.devicePixelRatio || 1, 2);
    const width = Math.max(1, Math.round(canvas.clientWidth * ratio));
    const height = Math.max(1, Math.round(canvas.clientHeight * ratio));
    if (canvas.width !== width || canvas.height !== height) {
      canvas.width = width;
      canvas.height = height;
    }
    gl.viewport(0, 0, width, height);
    gl.clearColor(0.025, 0.035, 0.055, 1);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    const modelRotation = rotation(angleX, angleY);
    gl.uniformMatrix4fv(gl.getUniformLocation(pipeline, 'rotation'), false, modelRotation);
    gl.uniformMatrix4fv(
      gl.getUniformLocation(pipeline, 'transform'),
      false,
      multiply(projection(width / height, distance), modelRotation),
    );
    gl.uniform1f(gl.getUniformLocation(pipeline, 'ambient'), ambient);
    gl.uniform2f(gl.getUniformLocation(pipeline, 'pan'), panX, panY);
    gl.uniform1f(gl.getUniformLocation(pipeline, 'pointSize'), pointSize * ratio);
    renderBatch(wire ? wireMesh : surface, wire ? gl.LINES : gl.TRIANGLES, true);
    renderBatch(lines, gl.LINES, false);
    renderBatch(points, gl.POINTS, false);
  };
  const controller = new AbortController();
  const {signal} = controller;
  canvas.addEventListener('pointerdown', event => {
    if (event.button !== 0 && event.button !== 2) return;
    drag = {
      id: event.pointerId, x: event.clientX, y: event.clientY, angleX, angleY, panX, panY,
      pan: event.button === 2 || event.shiftKey,
    };
    canvas.setPointerCapture(event.pointerId);
  }, {signal});
  canvas.addEventListener('pointermove', event => {
    if (!drag || drag.id !== event.pointerId) return;
    const dx = event.clientX - drag.x, dy = event.clientY - drag.y;
    if (drag.pan) {
      panX = drag.panX + 2 * dx / canvas.clientWidth;
      panY = drag.panY - 2 * dy / canvas.clientHeight;
    } else {
      angleY = drag.angleY + dx * 0.01;
      angleX = Math.max(-Math.PI / 2, Math.min(Math.PI / 2, drag.angleX + dy * 0.01));
    }
    draw();
  }, {signal});
  canvas.addEventListener('lostpointercapture', event => {
    if (drag?.id === event.pointerId) drag = null;
  }, {signal});
  canvas.addEventListener('contextmenu', event => event.preventDefault(), {signal});
  canvas.addEventListener('wheel', event => {
    event.preventDefault();
    distance = Math.max(2.6, Math.min(9, distance + event.deltaY * 0.003));
    draw();
  }, { passive: false, signal });
  const observer = new ResizeObserver(draw);
  observer.observe(canvas);
  draw();
  const disposeControls = bindPreviewControls(canvas, (enabled, intensity) => {
    wire = enabled;
    ambient = intensity;
    if (wire && surface && !wireMesh) {
      const data = geometry.surface;
      wireMesh = uploadBatch({
        positions: makeWire(data.positions),
        normals: makeWire(data.normals),
        colors: data.colors ? makeWire(data.colors) : null,
      });
    }
    draw();
  }, amount => {
    if (!drag) { angleY += amount; draw(); }
  });

  const controls = canvas.parentElement?.querySelector('.model-preview-controls');
  if (controls) {
    controls.querySelector('[data-model-wire]').parentElement.hidden = !surface;
    controls.querySelector('[data-model-light]').parentElement.hidden = !surface;
    const slider = controls.querySelector('[data-model-points]');
    if (slider) {
      slider.parentElement.hidden = !points;
      slider.addEventListener('input', () => { pointSize = Number(slider.value); draw(); }, {signal});
    }
  }

  // 返回释放函数：原生 WebGL 没有 renderer，删 buffer/program 后借 WEBGL_lose_context 主动丢上下文
  let disposed = false;
  return () => {
    if (disposed) return;
    disposed = true;
    controller.abort();
    disposeControls();
    observer.disconnect();
    buffers.forEach(buffer => gl.deleteBuffer(buffer));
    gl.deleteProgram(pipeline);
    gl.getExtension('WEBGL_lose_context')?.loseContext();
  };
}
