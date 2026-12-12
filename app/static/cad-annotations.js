// The dimension picture contains the author's formatted measurement, including
// unit conversions, manual overrides and tolerance strings. Draw that picture.
import * as THREE from './vendor/three/three.module.js';

const fontSize = 48;
const font = size => size + 'px sans-serif';
const maxTexturePixels = 16 * 1024 * 1024;

function glyphs(value,legacyTxt) {
  if (legacyTxt) value=value.replace(/%%(127|128|129)/g, (_, id) => ({127:'°',128:'±',129:'Ø'})[id]);
  return value.replace(/%%([cdp])/gi, (_, id) => ({c:'Ø', d:'°', p:'±'})[id.toLowerCase()])
    .replace(/%%[uok]/gi, '').replace(/\\U\+([0-9a-f]{4})/gi, (_, hex) => String.fromCharCode(parseInt(hex,16)));
}

// Each run is ordinary text or a pair of stacked values. Keep the values of
// tolerances and fractions instead of discarding the entire formatting command.
export function dimensionTextRows(raw,legacyTxt=false) {
  const text = glyphs(String(raw || '').slice(0,4096),legacyTxt);
  const rows = [[]];
  let plain = '';
  const flush = () => {
    if (plain) rows.at(-1).push({text:plain});
    plain = '';
  };
  for (let i=0; i<text.length; i++) {
    const c=text[i];
    if (c==='{' || c==='}') continue;
    if (c==='\n' || (c==='\\' && text[i+1]==='P')) {
      flush();
      if (rows.length>=30) break;
      rows.push([]);
      if (c==='\\') i++;
      continue;
    }
    if (c!=='\\' || i+1>=text.length) {plain+=c;continue;}
    const tag=text[++i];
    if ('\\{}'.includes(tag)) {plain+=tag;continue;}
    if (tag==='~') {plain+='\u00a0';continue;}
    if ('LlOoKk'.includes(tag)) continue;
    const end=text.indexOf(';',i+1);
    if (end!==-1 && 'Ss'.includes(tag)) {
      const body=text.slice(i+1,end);
      const split=body.search(/[#/^]/);
      if (split<0) plain+=body;
      else {
        flush();
        rows.at(-1).push({top:body.slice(0,split),bottom:body.slice(split+1).trimStart(),separator:body[split]});
      }
      i=end;
    } else if (end!==-1 && 'AaCcFfHhQqTtWwp'.includes(tag)) {
      i=end;
    } else plain+='\\'+tag;
  }
  flush();
  return rows;
}

function wrapRows(rows, maxWidth, ctx) {
  const out=[], segmenter=new Intl.Segmenter(undefined,{granularity:'word'});
  for (const row of rows) {
    if (row.reduce((sum,run)=>sum+run.width,0)<=maxWidth) {out.push(row);continue;}
    let line=[], used=0, spaces='';
    const append=run=>{
      if (run.text!==undefined && line.at(-1)?.text!==undefined) {
        line.at(-1).text+=run.text;line.at(-1).width+=run.width;
      } else line.push(run);
      used+=run.width;
    };
    const place=run=>{
      let padding=ctx.measureText(spaces).width;
      if (line.length && used+padding+run.width>maxWidth) {
        out.push(line);line=[];used=0;spaces='';padding=0;
      }
      if (spaces) append({text:spaces,width:padding});
      spaces='';append(run);
    };
    for (const run of row) {
      if (run.text===undefined) {place(run);continue;}
      for (const {segment} of segmenter.segment(run.text)) {
        if (/^[ \t]+$/.test(segment)) spaces+=segment;
        else place({text:segment,width:ctx.measureText(segment).width});
      }
    }
    out.push(line);
    if (out.length>240) throw new Error('图纸文字换行超过预览容量');
  }
  return out;
}

function layoutText(rows, wrapRatio) {
  const canvas=document.createElement('canvas'), ctx=canvas.getContext('2d');
  ctx.font=font(fontSize);
  const cap=ctx.measureText('H').actualBoundingBoxAscent || fontSize*.72;
  const lineHeight=fontSize*1.35, padding=3;
  for (const row of rows) {
    for (const run of row) {
      if (run.text!==undefined) {
        ctx.font=font(fontSize);run.width=ctx.measureText(run.text).width;
      } else {
        ctx.font=font(fontSize*.62);
        run.width=Math.max(ctx.measureText(run.top).width,ctx.measureText(run.bottom).width)+4;
      }
    }
  }
  ctx.font=font(fontSize);
  if (wrapRatio>0) rows=wrapRows(rows,wrapRatio*cap,ctx);
  const maxWidth=Math.max(0,...rows.map(row=>row.reduce((sum,run)=>sum+run.width,0)));
  if (!maxWidth) return null;
  const width=Math.ceil(maxWidth)+padding*2, height=Math.ceil(rows.length*lineHeight)+padding*2;
  const ratio=Math.min(1,2048/width,1024/height);
  canvas.width=Math.ceil(width*ratio);canvas.height=Math.ceil(height*ratio);
  ctx.scale(ratio,ratio);ctx.textBaseline='alphabetic';ctx.fillStyle='white';ctx.strokeStyle='white';
  for (const [i,row] of rows.entries()) {
    let x=padding;
    const baseline=padding+i*lineHeight+fontSize;
    for (const run of row) {
      if (run.text!==undefined) {
        ctx.font=font(fontSize);ctx.textAlign='left';ctx.fillText(run.text,x,baseline);
      } else {
        ctx.font=font(fontSize*.62);ctx.textAlign='center';
        const mid=x+run.width/2;
        ctx.fillText(run.top,mid,baseline-cap*.56);ctx.fillText(run.bottom,mid,baseline+cap*.23);
        if (run.separator!=='^') {
          ctx.beginPath();
          const y=baseline-cap*.48;
          ctx.moveTo(x+1,y+(run.separator==='#'?3:0));ctx.lineTo(x+run.width-1,y);ctx.stroke();
        }
      }
      x+=run.width;
    }
  }
  return {canvas,width,height,cap,baseline:padding+fontSize};
}

export function makeCadLabels() {
  const cache=new Map();
  let pixels=0, full=false;
  return function cadLabel(entity, color, legacyTxt=false, wrap=false) {
    const raw=String(entity.text||'');
    if (!raw.trim()) return null;
    const textHeight=Number(entity.height ?? entity.textHeight ?? 1);
    if (!Number.isFinite(textHeight) || textHeight<=0) throw new Error('图纸文字高度无效');
    const wrapRatio=wrap && entity.width>0 ? entity.width/textHeight : 0;
    const key=(legacyTxt?'1:':'0:')+wrapRatio+':'+raw;
    let label=cache.get(key);
    if (!label) {
      if (full) throw new Error('标注文字超过预览容量，部分文字未显示');
      const layout=layoutText(dimensionTextRows(raw,legacyTxt),wrapRatio);
      if (!layout) return null;
      const area=layout.canvas.width*layout.canvas.height;
      if (pixels+area>maxTexturePixels) {full=true;throw new Error('标注文字超过预览容量，部分文字未显示');}
      pixels+=area;
      const texture=new THREE.CanvasTexture(layout.canvas);
      texture.colorSpace=THREE.SRGBColorSpace;
      label={...layout,texture};
      cache.set(key,label);
    }
    const scale=textHeight/label.cap, width=label.width*scale, height=label.height*scale;
    let x=0, y=1-label.baseline/label.height, anchor, angle;
    if (entity.type==='MTEXT') {
      const align=Math.max(0,Math.min(8,(entity.attachmentPoint||1)-1));
      x=(align%3)/2; y=1-Math.floor(align/3)/2;
      anchor=entity.position;
      const dir=entity.directionVector;
      angle=dir && (dir.x || dir.y) ? Math.atan2(dir.y,dir.x) : THREE.MathUtils.degToRad(entity.rotation||0);
    } else {
      const horizontal=entity.halign||0, vertical=entity.valign||0;
      x=horizontal===2?1:(horizontal===1 || horizontal===4 ? .5 : 0);
      if (vertical) y=(vertical-1)/2;
      if (horizontal===4) y=.5;
      const fitted=horizontal===3 || horizontal===5;
      anchor=(horizontal || vertical) && !fitted ? entity.endPoint||entity.startPoint : entity.startPoint;
      angle=THREE.MathUtils.degToRad(entity.rotation||0);
      if (fitted && entity.startPoint && entity.endPoint) {
        const dx=entity.endPoint.x-entity.startPoint.x,dy=entity.endPoint.y-entity.startPoint.y;
        if (dx || dy) angle=Math.atan2(dy,dx);
      }
    }
    if (!anchor) throw new Error('图纸缺少文字位置');
    const geometry=new THREE.PlaneGeometry(width,height);
    geometry.translate((.5-x)*width,(.5-y)*height,0);
    if (entity.oblique && Math.abs(entity.oblique)<90) {
      geometry.applyMatrix4(new THREE.Matrix4().set(1,Math.tan(THREE.MathUtils.degToRad(entity.oblique)),0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1));
    }
    const material=new THREE.MeshBasicMaterial({map:label.texture,color,transparent:true,side:THREE.DoubleSide,depthWrite:false});
    const mesh=new THREE.Mesh(geometry,material);
    mesh.name=raw;mesh.userData.cadLabel=true;
    mesh.position.set(anchor.x,anchor.y,anchor.z||0);mesh.rotation.z=angle;
    if (entity.type==='TEXT') {
      if ((entity.halign===3 || entity.halign===5) && entity.endPoint && entity.startPoint) {
        const distance=Math.hypot(entity.endPoint.x-entity.startPoint.x,entity.endPoint.y-entity.startPoint.y);
        if (distance>0) {
          mesh.scale.x=distance/width;
          if (entity.halign===3) mesh.scale.y=mesh.scale.x;
        }
      } else mesh.scale.x=entity.xScale || 1;
      if (entity.generationFlags&2) mesh.scale.x*=-1;
      if (entity.generationFlags&4) mesh.scale.y*=-1;
    }
    return mesh;
  };
}
