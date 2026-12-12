// A web page cannot discover a file picker's absolute path. Use the editor
// folder supplied by the person downloading the XML, without sending it to NAS.
function folderURL(folder) {
  const drive = /^([A-Za-z]):[\\/]/.exec(folder);
  const unix = folder.startsWith('/') && !folder.startsWith('//');
  if ((!drive && !unix) || /[\x00-\x1f]/.test(folder)) {
    throw new Error('请输入剪辑电脑上的完整目录，例如 /Volumes/Data/素材 或 D:\\素材。网络共享请使用挂载目录或盘符。');
  }
  const parts = drive ? folder.slice(3).split(/[\\/]/) : folder.slice(1).split('/');
  if (parts.includes('.') || parts.includes('..')) throw new Error('原片目录请使用完整路径，省略 . 或 ..。');
  const segments = parts.filter(Boolean).map(encodeURIComponent);
  if (drive) segments.unshift(drive[1].toUpperCase() + ':');
  return 'file://localhost/' + (segments.length ? segments.join('/') + '/' : '');
}

function linkXML(text, folder, match = null) {
  const xml = new DOMParser().parseFromString(text, 'application/xml');
  if (xml.querySelector('parsererror')) throw new Error('无法读取导出的 XML。');
  const isPremiere = xml.documentElement.tagName === 'xmeml';
  if (!isPremiere && xml.documentElement.tagName !== 'fcpxml') throw new Error('不支持此剪辑文件格式。');
  const references = xml.querySelectorAll(isPremiere ? 'file > pathurl' : 'asset > media-rep[kind="original-media"]');
  for (const reference of references) {
    const parent = reference.parentElement;
    const name = isPremiere ? parent.querySelector('name')?.textContent : parent.getAttribute('name');
    if (!name || name === '.' || name === '..' || /[\\/\x00-\x1f]/.test(name)) throw new Error('无法确定导出版本的原片名称。');
    if (match && match.name !== name) throw new Error('原片清单与时间线不一致，请重新导出。');
    const url = folder + (match ? match.path.split('/').map(encodeURIComponent).join('/') : encodeURIComponent(name));
    if (isPremiere) reference.textContent = url;
    else reference.setAttribute('src', url);
  }
  if (!references.length && match) throw new Error('时间线缺少原片引用。');
  if (!references.length) return text; // An asset-wide comment may be a gap with no media.
  const serialized = new XMLSerializer().serializeToString(xml);
  return serialized.startsWith('<?xml ') ? serialized : '<?xml version="1.0" encoding="UTF-8"?>\n' + serialized;
}

export async function linkReviewMedia(blob, directory) {
  const folder = folderURL(directory);
  if (blob.type.split(';')[0] !== 'application/zip') {
    return new Blob([linkXML(await blob.text(), folder)], {type: blob.type});
  }
  const {unzipSync, zipSync, strFromU8, strToU8} = await import('./vendor/three/fflate.module.js');
  const entries = unzipSync(new Uint8Array(await blob.arrayBuffer()));
  for (const [name, bytes] of Object.entries(entries)) {
    if (/\.(xml|fcpxml)$/i.test(name)) entries[name] = strToU8(linkXML(strFromU8(bytes), folder));
  }
  return new Blob([zipSync(entries)], {type: 'application/zip'});
}

// Project exports are kept in memory until confirmation. The private manifest
// is removed before delivery and gaps (non-video comments) stay untouched.
export async function projectMediaPlan(blob, directory) {
  const folder = folderURL(directory);
  const windows = /^[A-Za-z]:/.test(directory);
  const {unzipSync, zipSync, strFromU8, strToU8} = await import('./vendor/three/fflate.module.js');
  const entries = unzipSync(new Uint8Array(await blob.arrayBuffer()));
  if (!entries['media.json']) throw new Error('未收到原片清单，请更新工作台后重试。');
  const manifest = JSON.parse(strFromU8(entries['media.json']));
  delete entries['media.json'];
  function download(rows) {
    const files = {...entries};
    for (const row of rows) {
      const xml = strFromU8(entries[row.entry]);
      files[row.entry] = strToU8(linkXML(xml, folder, row));
    }
    const names = Object.keys(files);
    if (names.length === 1) {
      return {file: new Blob([files[names[0]]], {type: 'application/xml'}), name: names[0]};
    }
    return {file: new Blob([zipSync(files)], {type: 'application/zip'})};
  }
  return {manifest, windows, download};
}
