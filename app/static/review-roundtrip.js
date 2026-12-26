// Read two single-timeline files locally. Never attach parsed nodes to the DOM.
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

// Marker EDL has no reliable rate or sequence origin. Compare record timecodes
// directly, without silently assuming 25 fps or inferring a timeline from reel IDs.
function readEdl(text) {
  const lines = text.trim().split(/\r\n?|\n/, 200001);
  if (lines.length > 200000 || !/^TITLE\s*:/i.test(lines[0])) fail('请选择 Resolve 时间线标记 EDL');
  const markers = [];
  let drop, pending;
  const time = value => {
    const parts = /^([01]\d|2[0-3]):([0-5]\d):([0-5]\d)([:;])(\d{2,3})$/.exec(value);
    if (!parts || Number(parts[5]) >= 120 || (drop === 'NDF' && parts[4] === ';'))
      fail('EDL 时间码格式错误，请核对帧率和丢帧设置');
    return value.slice(0,8) + (drop === 'DF' ? ';' : ':') + String(Number(parts[5])).padStart(2,'0');
  };
  for (let i=1; i<lines.length; i++) {
    const line = lines[i].trim();
    if (!line) continue;
    if (!pending) {
      const mode = /^FCM:\s*(NON-DROP|DROP) FRAME$/i.exec(line);
      if (mode && !drop) {
        drop = mode[1].toUpperCase() === 'DROP' ? 'DF' : 'NDF';
        continue;
      }
      if (!drop) fail('EDL 缺少 FCM 丢帧模式');
      const fields = line.split(/\s+/);
      if (fields.length !== 8 || !/^\d+$/.test(fields[0]) || fields[2] !== 'V' || fields[3] !== 'C')
        fail(`EDL 第 ${i+1} 行不是标记事件，请导出时间线标记而非剪辑片段`);
      const [, , at, end] = fields.slice(4).map(time);
      pending = {at, end, lines: []};
      continue;
    }
    const split = line.indexOf('|C:');
    if (split === -1) {
      if (/^\d+\s+\S+\s+V\s+C\s+\d\d:/.test(line)) fail(`EDL 第 ${i+1} 行前缺少标记说明`);
      pending.lines.push(line);
      continue;
    }
    const detail = /^\|C:([^\s|]+)\s+\|M:([^|]*)\|D:(\d+)$/.exec(line.slice(split));
    if (!detail || integer(detail[3]) < 1) fail(`EDL 第 ${i+1} 行的标记名称、颜色或时长无效`);
    if (split) pending.lines.push(line.slice(0, split));
    markers.push({at: pending.at, end: pending.end, length: integer(detail[3]), color: detail[1],
      label: clean(detail[2]), note: clean(pending.lines.join(' '))});
    pending = null;
  }
  if (pending || !drop) fail('EDL 不完整，请核对最后一条标记和丢帧设置');
  return {drop, markers};
}

async function readFile(file) {
  if (!file?.size || file.size > 8*1024*1024) fail('请选择两个不超过 8 MB 的标记文件');
  try {
    return new TextDecoder('utf-8',{fatal:true}).decode(await file.arrayBuffer());
  } catch {
    fail('无法读取标记文件，请先确认使用 UTF-8 编码');
  }
}

function parse(text, format) {
  if (format === 'edl') return readEdl(text);
  text = text.replace(/<!DOCTYPE\s+(?:xmeml|fcpxml)\s*>/i, '');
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

function details(missing, added, edl) {
  const position = m => edl ? m.at : '第 ' + m.at + ' 帧';
  const byFrame = new Map(), byLabel = new Map();
  function addUnique(group, key, marker) {
    group.set(key, group.has(key) ? null : marker);
  }
  const before = new Map();
  for (const m of missing) if (m.label) addUnique(before,m.label,m);
  for (const m of added) {
    addUnique(byFrame,m.at,m);
    if (m.label) addUnique(byLabel,m.label,m);
  }
  const hints = [];
  // Never print private comment text. A repeated label is not a reliable ID.
  for (const m of missing.slice(0,5)) {
    const sameLabel = byLabel.get(m.label);
    if (sameLabel && before.get(m.label) && sameLabel.at !== m.at && sameLabel.note === m.note) {
      hints.push(`${position(m)} 可能移至 ${position(sameLabel)}`);
      continue;
    }
    const other = byFrame.get(m.at);
    if (!other) {
      hints.push(`请核对 ${position(m)}`);
      continue;
    }
    const changed = [];
    if (other.length !== m.length || other.end !== m.end) changed.push('时长或结束点');
    if (other.label !== m.label) changed.push('标题');
    if (other.note !== m.note) changed.push('备注');
    if (other.color !== m.color) changed.push('颜色');
    hints.push(`${position(m)} 的${changed.join('、')}不同`);
  }
  if (!missing.length && added.length) hints.push('多出的标记位于 ' + added.slice(0,5).map(position).join('、'));
  return hints.join('。') + (hints.length ? '。' : '');
}

export async function checkTimeline(original, returned, format) {
  const [left,right] = await Promise.all([readFile(original), readFile(returned)]);
  const a = parse(left,format), b = left === right ? a : parse(right,format);
  const warning = left === right ? '两份文件内容相同，请确认第二份是从剪辑软件重新导出的。' : '';
  const edl = format === 'edl';
  if (!a.markers.length) fail('第一份文件中没有可核对的审阅标记');
  if (!['DF','NDF'].includes(a.drop) || !['DF','NDF'].includes(b.drop)) fail('缺少丢帧格式信息');
  if (a.drop !== b.drop || (!edl && a.start !== b.start))
    fail(edl ? '两份 EDL 丢帧模式不同，请核对 Resolve 时间线设置' : '时间线起点或丢帧模式发生变化');
  if (!edl && Math.abs(a.fps-b.fps)>.00001) fail('帧率不一致，请检查剪辑序列设置');
  // Preserve duplicates and ignore order, including same-frame comments.
  const copies = new Map();
  for (const m of b.markers) {
    const key = JSON.stringify(m);
    if (!copies.has(key)) copies.set(key,[]);
    copies.get(key).push(m);
  }
  const missing = a.markers.filter(m => !copies.get(JSON.stringify(m))?.pop());
  const matched = a.markers.length - missing.length;
  const added = [...copies.values()].flat();
  const caveat = edl ? 'EDL 未核验帧率和时间线起点，请在 Resolve 中确认。' : '';
  if (!added.length && !missing.length)
    return warning + (edl ? `两份 EDL 的 ${matched} 条标记一致，丢帧模式一致。${caveat}`
               : `两份 XML 的 ${matched} 条标记一致，帧率、起点和丢帧模式一致。`);
  const summary = `原有 ${a.markers.length} 条，一致 ${matched} 条，缺失或有变化 ${missing.length} 条，回导中另有 ${added.length} 条未匹配。`;
  return summary + details(missing, added, edl) + (edl ? caveat : '帧号从零起算。');
}
