// Read two single-timeline XMLs locally. Never attach parsed nodes to the DOM.
const fail = text => { throw new Error(text); };
function integer(value) {
  if (!/^-?\d+$/.test(value || '') || !Number.isSafeInteger(Number(value))) fail('无法读取帧号');
  return Number(value);
}
function seconds(value) {
  const match = /^(-?\d+)(?:\/(\d+))?s$/.exec(value || '');
  if (!match || Number(match[2]) === 0) fail('无法读取 FCPXML 时间');
  return integer(match[1]) / integer(match[2] || '1');
}
function frame(value) {
  if (!Number.isSafeInteger(Math.round(value)) || Math.abs(value - Math.round(value)) > .001)
    fail('存在未落在整帧的时间点，请核对时间线帧率');
  return Math.round(value);
}
function single(root, selector) {
  const nodes = root.querySelectorAll(selector);
  if (nodes.length !== 1) fail('请选择只包含一条审阅时间线的 XML');
  return nodes[0];
}
const clean = text => (text || '').normalize('NFC').replace(/\s+/g,' ').trim();

async function parse(file, format) {
  if (!file?.size || file.size > 8*1024*1024) fail('请选择两个不超过 8 MB 的 XML 文件');
  const text = (await file.text()).replace(/<!DOCTYPE\s+(?:xmeml|fcpxml)\s*>/i, '');
  if (/<!DOCTYPE|<!ENTITY|<\?xml-stylesheet/i.test(text)) fail('不支持外部定义或自定义实体');
  const doc = new DOMParser().parseFromString(text, 'application/xml');
  const root = doc.documentElement;
  if (doc.querySelector('parsererror') || root.localName !== (format === 'premiere' ? 'xmeml' : 'fcpxml'))
    fail('XML 无法解析或与所选剪辑格式不一致');
  if (format === 'premiere') {
    const seq = single(doc,'sequence');
    const value = (node, key) => node.querySelector(':scope > '+key)?.textContent?.trim();
    const nominal = integer(value(seq, 'rate > timebase'));
    const ntsc = value(seq, 'rate > ntsc')?.toUpperCase();
    if (!['TRUE','FALSE'].includes(ntsc) || nominal < 1) fail('时间线帧率缺失');
    return {
      fps: nominal * (ntsc === 'TRUE' ? 1000/1001 : 1),
      start: integer(value(seq,'timecode > frame')),
      drop: value(seq,'timecode > displayformat'),
      markers: [...seq.querySelectorAll(':scope > marker')].map(node => ({
        at: integer(value(node,'in')), end: integer(value(node,'out') ?? '-1'),
        label: clean(value(node,'name')), note: clean(value(node,'comment'))
      }))
    };
  }
  const seq = single(doc,'project > sequence');
  const formats = [...doc.querySelectorAll('resources > format')].filter(n=>n.id===seq.getAttribute('format'));
  if (formats.length !== 1) fail('找不到时间线格式');
  const fps = 1 / seconds(formats[0].getAttribute('frameDuration'));
  if (!(fps>0 && fps<=240)) fail('帧率不受支持');
  const origin = seconds(seq.getAttribute('tcStart') || '0s');
  const spine = single(seq,':scope > spine');
  if (spine.children.length !== 1 || !spine.firstElementChild.matches('asset-clip,clip,gap'))
    fail('目前只核对单段审阅时间线，请在剪辑前回导');
  const clip = spine.firstElementChild;
  const source = seconds(clip.getAttribute('start') || '0s');
  const offset = clip.hasAttribute('offset') ? seconds(clip.getAttribute('offset')) : origin;
  const markers = [...clip.querySelectorAll(':scope > marker')].map(node => ({
    at: frame((seconds(node.getAttribute('start')) - source + offset - origin)*fps),
    end: -1, label: clean(node.getAttribute('value')), note: clean(node.getAttribute('note'))
  }));
  if (markers.length !== seq.querySelectorAll('marker').length) fail('不支持嵌套片段中的标记');
  return {fps,start:frame(origin*fps),drop:seq.getAttribute('tcFormat') || 'NDF',markers};
}

export async function checkTimeline(original, returned, format) {
  const [a,b] = await Promise.all([parse(original,format),parse(returned,format)]);
  if (!a.markers.length) fail('第一份文件中没有可核对的审阅标记');
  if (!['DF','NDF'].includes(a.drop) || !['DF','NDF'].includes(b.drop)) fail('缺少丢帧格式信息');
  if (Math.abs(a.fps-b.fps)>.00001) fail('帧率不一致，请检查剪辑序列设置');
  if (a.start!==b.start || a.drop!==b.drop) fail('时间线起点或丢帧模式发生变化');
  // Count identical markers individually, even when several share a frame.
  const copies=new Map();
  for (const m of b.markers) {
    const key=JSON.stringify(m);
    copies.set(key,(copies.get(key)||0)+1);
  }
  const missing=[];
  for (const m of a.markers) {
    const key=JSON.stringify(m);
    if (copies.get(key)) copies.set(key,copies.get(key)-1);
    else missing.push(m.at);
  }
  const matched = a.markers.length - missing.length;
  const extra = b.markers.length - matched;
  if (!extra && !missing.length)
    return `两份 XML 的 ${matched} 条标记一致，帧率、起点和丢帧模式一致。`;
  const where = missing.length ? ' 请核对从零起算的第 '+missing.slice(0,5).join('、')+' 帧。' : '';
  return `原有 ${a.markers.length} 条，一致 ${matched} 条，缺失或有变化 ${missing.length} 条，回导中另有 ${extra} 条未匹配。${where}`;
}
