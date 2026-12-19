globalThis.NASClipper = (() => {
const extension = globalThis.browser ?? globalThis.chrome;
const maximumBytes = 20 * 1024 * 1024;
const pendingStorage = extension.storage.session || extension.storage.local;

function webUrl(value) {
  const url = new URL(value);
  if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password) {
    throw new Error('仅支持普通 HTTP 或 HTTPS 网页地址');
  }
  return url;
}

function permission(url) {
  return { origins: [`${url.protocol}//${url.hostname}/*`] };
}

function sourcePage(value) {
  try {
    const url = webUrl(value);
    const ids = url.searchParams.getAll('id');
    const product = ['item.taobao.com','detail.tmall.com'].includes(url.hostname) &&
      url.pathname==='/item.htm' && ids.length===1 && /^\d{1,30}$/.test(ids[0]);
    url.search = product ? '?id='+ids[0] : '';
    url.hash = '';
    return url.href;
  } catch { return ''; }
}

async function readMedia(response, kind = 'image') {
  if (!response.ok) throw new Error(`读取素材失败（${response.status}）`);
  const limit = kind === 'video' ? 5 * maximumBytes : maximumBytes;
  if (/text\/html/i.test(response.headers.get('content-type') || '')) throw new Error('素材地址返回了网页，可能需要登录或已失效');
  if (Number(response.headers.get('content-length')) > limit) throw new Error(kind === 'video' ? '视频超过 100 MB' : '图片超过 20 MB');
  const reader = response.body.getReader();
  const parts = [];
  let bytes = 0;
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      bytes += value.byteLength;
      if (bytes > limit) throw new Error(kind === 'video' ? '视频超过 100 MB' : '图片超过 20 MB');
      parts.push(value);
    }
  } finally { await reader.cancel(); }
  return new Blob(parts, {type: response.headers.get('content-type')?.split(';')[0] || 'application/octet-stream'});
}

function parseTags(value) {
  const tags = [...new Set(String(value || '').split(/[,，\n]/).map(tag => tag.trim().replace(/\s+/g, ' ')).filter(Boolean))];
  if (tags.length > 20 || tags.some(tag => [...tag].length > 40)) throw new Error('最多 20 个标签，每个不超过 40 个字');
  return tags;
}

async function uploadReceipt(connection, media, title, page, prompt = '', kind = 'image', author = '', options = {}) {
  const response = await fetch(connection.endpoint + '/api/capture/' + ({video: 'videos', link: 'links', image: 'images'}[kind]), {
    method: 'POST',
    headers: {
      Authorization: 'Bearer ' + connection.token,
      'Content-Type': 'application/octet-stream',
      'X-Filename': encodeURIComponent(title.slice(0, 90)),
      'X-Capture-Source': encodeURIComponent(sourcePage(page).slice(0, 900)),
      'X-Capture-Prompt': encodeURIComponent(prompt.slice(0, 400)),
      'X-Capture-Author': encodeURIComponent(author.slice(0, 120)),
      'X-Capture-Tags': encodeURIComponent(JSON.stringify(options.tags || [])),
      'X-Capture-Folder': String(options.folderId || ''),
    },
    body: media, credentials: 'omit', redirect: 'error', signal: AbortSignal.timeout(120000),
  });
  if (!response.ok) {
    const error = new Error('入库失败（' + response.status + '）');
    error.status = response.status;
    throw error;
  }
  const result = await response.json();
  if (!Number.isSafeInteger(result.asset_id) || result.asset_id < 1 ||
      !Number.isSafeInteger(result.project_id) || result.project_id < 1) throw new Error('缺少 NAS 入库回执');
  return result;
}

function safeFilename(title, suffix) {
  let name = String(title || '网页素材').normalize('NFC').replace(/[\x00-\x1f\x7f/\\:*?"<>|\u202a-\u202e\u2066-\u2069]/g, '_')
    .replace(/^[.\s]+|[.\s]+$/g, '').slice(0, 110) || '网页素材';
  if (suffix && !name.toLowerCase().endsWith(suffix)) name = name.replace(/\.[a-z0-9]{1,5}$/i, '') + suffix;
  return name;
}

async function downloadBlob(blob, filename) {
  if (!await extension.permissions.contains({permissions:['downloads']})) throw new Error('请先在采集工作台允许保存到电脑');
  let url, objectUrl = false;
  if (typeof URL.createObjectURL === 'function') { url = URL.createObjectURL(blob); objectUrl = true; }
  else {
    const bytes = new Uint8Array(await blob.arrayBuffer());
    let binary = '';
    for (let offset=0; offset<bytes.length; offset+=32768) binary += String.fromCharCode(...bytes.subarray(offset,offset+32768));
    url = `data:${blob.type || 'application/octet-stream'};base64,${btoa(binary)}`;
  }
  let listener, timer;
  try {
    const id = await extension.downloads.download({url, filename:'NAS AI Space/' + filename, conflictAction:'uniquify',saveAs:false});
    return await new Promise((resolve,reject) => {
      let settled = false;
      async function check() {
        if (settled) return;
        try {
          const [item] = await extension.downloads.search({id});
          if (item?.state === 'complete') { settled=true; resolve(item.filename.split(/[/\\]/).pop()); }
          else if (item?.state === 'interrupted') { settled=true; reject(new Error('下载未完成：' + (item.error || '已取消'))); }
        } catch(error) { settled=true; reject(error); }
      }
      listener = delta => { if (delta.id === id) check(); };
      extension.downloads.onChanged.addListener(listener);
      timer = setTimeout(() => { if (!settled) { settled=true; reject(new Error('下载仍未确认完成，请检查浏览器下载记录')); } },120000);
      check();
    });
  } finally {
    if (listener) extension.downloads.onChanged.removeListener(listener);
    clearTimeout(timer);
    if (objectUrl) URL.revokeObjectURL(url);
  }
}

async function saveMedia(connection, options, media, title, page, prompt = '', kind = 'image', author = '') {
  if (options.destination === 'nas') {
    if (!connection) throw new Error('请先连接 NAS 项目，或切换为保存到电脑');
    return NASUploadQueue.saveOne(connection, options, media, title, page, prompt, kind, author);
  }
  const suffixes = {'image/png':'.png','image/jpeg':'.jpg','image/webp':'.webp','image/gif':'.gif','image/svg+xml':'.svg','video/mp4':'.mp4'};
  const blob = kind === 'link' ? new Blob([webUrl(media).href + '\n'],{type:'text/plain;charset=utf-8'}) : media;
  const suffix = kind === 'link' ? '.txt' : suffixes[blob.type] || (kind === 'video' ? '.mp4' : kind === 'svg' ? '.svg' : '');
  const name = await downloadBlob(blob, safeFilename(title, suffix));
  if (options.metadata !== false) {
    const metadata = {file:name, source:sourcePage(page), tags:options.tags || [], prompt, author, saved_at:new Date().toISOString()};
    try { await downloadBlob(new Blob([JSON.stringify(metadata,null,2)+'\n'],{type:'application/json'}),safeFilename(name + '.capture', '.json')); }
    catch(error) { throw new Error(`素材「${name}」已下载，但说明文件失败：${error.message}`); }
  }
  return name;
}

return { extension, webUrl, permission, sourcePage, readMedia, uploadReceipt, pendingStorage, parseTags, safeFilename, downloadBlob, saveMedia };
})();
