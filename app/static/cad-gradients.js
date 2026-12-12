import {MeshBasicMaterial,Vector3} from './vendor/three/three.core.js';

const families = ['LINEAR','CYLINDER','SPHERICAL','HEMISPHERICAL','CURVED'];
const gradientShader = `
uniform vec3 hatchStart;
uniform vec3 hatchEnd;
uniform int hatchFamily;
uniform float hatchShift;
uniform float hatchAspect;
uniform bool hatchInverted;

float hatchWeight(vec2 uv, float shifted) {
  float x = uv.x - (0.5 - 0.15 * shifted);
  if (hatchFamily == 0) {
    return mix(uv.x, uv.x + 0.4 * uv.x * (1.0 - uv.x), shifted);
  }
  if (hatchFamily == 1) {
    float halfWidth = x < 0.0 ? 0.5 - 0.15 * shifted : 0.5 + 0.15 * shifted;
    float distanceToAxis = clamp(abs(x) / halfWidth, 0.0, 1.0);
    float centered = 1.0 - distanceToAxis * distanceToAxis;
    // The shifted cylinder has a wider dark band in the inverted preset.
    float ridge = min(1.0, (1.0 - distanceToAxis) * (hatchInverted ? 1.65 : 1.12));
    return mix(centered, ridge, shifted);
  }
  if (hatchFamily == 2) {
    vec2 delta = vec2((uv.x - (0.5 - 0.27 * shifted)) * hatchAspect, uv.y - (0.5 + 0.34 * shifted));
    float radius = max(hatchAspect, 1.0) * mix(0.55, 1.15, shifted);
    float distanceToCenter = length(delta) / radius;
    return 1.0 - mix(smoothstep(0.0, 1.0, distanceToCenter), min(1.0, distanceToCenter), shifted);
  }
  float lateral = (uv.x - (0.5 - 0.5 * shifted)) * hatchAspect;
  if (hatchFamily == 3) {
    float radius = length(vec2(lateral, uv.y));
    return 1.0 - mix(smoothstep(0.0, 1.0, radius), min(1.0, radius / 1.45), shifted);
  }
  float parabola = uv.y + 0.16 * lateral * lateral;
  return mix(1.0 - smoothstep(0.0, 1.0, parabola), clamp(1.15 - parabola, 0.0, 1.0), shifted);
}
`;

function encodedRgb(rgb) {
  return new Vector3((rgb >> 16) / 255, ((rgb >> 8) & 255) / 255, (rgb & 255) / 255);
}

export function hatchGradientMaterial(gradient, options) {
  const material = new MeshBasicMaterial({...options,toneMapped:false});
  // Use the same UVs after clipping and reuse a single compiled program across color pairs.
  material.defines = {...material.defines,USE_UV:''};
  material.onBeforeCompile = shader => {
    Object.assign(shader.uniforms,{
      hatchStart:{value:encodedRgb(gradient.colors[0])},
      hatchEnd:{value:encodedRgb(gradient.colors[1])},
      hatchFamily:{value:families.indexOf(gradient.name.replace(/^INV/,''))},
      hatchInverted:{value:gradient.name.startsWith('INV')},
      hatchAspect:{value:gradient.aspect}, hatchShift:{value:gradient.shift},
    });
    shader.fragmentShader = shader.fragmentShader.replace('void main() {', gradientShader+'\nvoid main() {')
      .replace('#include <color_fragment>',`
        float weight = mix(hatchWeight(vUv,0.0), hatchWeight(vUv,1.0), hatchShift);
        if (hatchInverted) weight = 1.0 - weight;
        diffuseColor = sRGBTransferEOTF(vec4(mix(hatchStart,hatchEnd,weight),diffuseColor.a));
      `);
  };
  return material;
}
