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
    url.search = '';
    url.hash = '';
    return url.href;
  } catch { return ''; }
}

async function readMedia(response, kind = 'image') {
  if (!response.ok) throw new Error(`读取素材失败（${response.status}）`);
  const limit = kind === 'video' ? 5 * maximumBytes : maximumBytes;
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
  return new Blob(parts);
}

async function upload(connection, media, title, page, prompt = '', kind = 'image', author = '') {
  const response = await fetch(connection.endpoint + '/api/capture/' + ({video: 'videos', link: 'links', image: 'images'}[kind]), {
    method: 'POST',
    headers: {
      Authorization: 'Bearer ' + connection.token,
      'Content-Type': 'application/octet-stream',
      'X-Filename': encodeURIComponent(title.slice(0, 90)),
      'X-Capture-Source': encodeURIComponent(sourcePage(page).slice(0, 900)),
      'X-Capture-Prompt': encodeURIComponent(prompt.slice(0, 400)),
      'X-Capture-Author': encodeURIComponent(author.slice(0, 120)),
    },
    body: media, credentials: 'omit', redirect: 'error', signal: AbortSignal.timeout(120000),
  });
  const result = await response.json();
  if (!response.ok) throw new Error(typeof result.detail === 'string' ? result.detail : `入库失败（${response.status}）`);
  return result.title;
}

return { extension, webUrl, permission, sourcePage, readMedia, upload, pendingStorage };
})();
