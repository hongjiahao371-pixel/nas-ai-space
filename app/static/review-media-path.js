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

function linkXML(text, folder) {
  const xml = new DOMParser().parseFromString(text, 'application/xml');
  if (xml.querySelector('parsererror')) throw new Error('无法读取导出的 XML。');
  const isPremiere = xml.documentElement.tagName === 'xmeml';
  if (!isPremiere && xml.documentElement.tagName !== 'fcpxml') throw new Error('不支持此剪辑文件格式。');
  const references = xml.querySelectorAll(isPremiere ? 'file > pathurl' : 'asset > media-rep[kind="original-media"]');
  for (const reference of references) {
    const parent = reference.parentElement;
    const name = isPremiere ? parent.querySelector('name')?.textContent : parent.getAttribute('name');
    if (!name || name === '.' || name === '..' || /[\\/\x00-\x1f]/.test(name)) throw new Error('无法确定导出版本的原片名称。');
    const url = folder + encodeURIComponent(name);
    if (isPremiere) reference.textContent = url;
    else reference.setAttribute('src', url);
  }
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
