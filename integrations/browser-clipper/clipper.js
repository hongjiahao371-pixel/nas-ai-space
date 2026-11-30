const form = document.querySelector('#configuration');
const action = document.querySelector('#capture');
const scan = document.querySelector('#scan');
const batch = document.querySelector('#batch');
const status = document.querySelector('#status');
const captureId = new URLSearchParams(location.search).get('capture');
const sourceTabId = Number(new URLSearchParams(location.search).get('tab')) || null;
const requestedTool = new URLSearchParams(location.search).get('tool');
const {extension, webUrl, permission, sourcePage, readMedia, upload, pendingStorage} = NASClipper;
const gestureButtons = document.querySelectorAll('[data-capture-tool]');
let pending;
let connection;
let pageMaterials;

async function sourceTab() {
  const tab = sourceTabId ? await extension.tabs.get(sourceTabId)
    : (await extension.tabs.query({active:true, currentWindow:true}))[0];
  webUrl(tab?.url);
  return tab;
}

async function launchPageTool(tool) {
  const tab = await sourceTab();
  if (sourceTabId) await extension.tabs.update(tab.id, {active:true});
  await extension.scripting.executeScript({target:{tabId:tab.id},files:['page-tools.js']});
  await extension.tabs.sendMessage(tab.id,{action:'nas-capture-tool',tool});
  window.close();
}

async function resumeRequestedTool() {
  if (!sourceTabId || !connection) return;
  if (requestedTool === 'batch') scan.click();
  else if (['drag', 'region'].includes(requestedTool)) await launchPageTool(requestedTool);
}

form.addEventListener('submit', async event => {
  event.preventDefault();
  try {
    const url = webUrl(form.elements.endpoint.value.trim());
    if (url.pathname !== '/' || url.search || url.hash) throw new Error('请填写服务地址及端口');
    const token = form.elements.token.value.trim();
    if (!/^[A-Za-z0-9_-]{40,64}$/.test(token)) throw new Error('采集密钥格式不正确');
    if (!await extension.permissions.request(permission(url))) throw new Error('未授权访问该 NAS 地址');
    connection = { endpoint: url.origin, token };
    await extension.storage.local.set({ connection });
    action.disabled = false;
    scan.disabled = false;
    gestureButtons.forEach(button => { button.disabled = false; });
    status.textContent = '连接已保存';
    await resumeRequestedTool();
  } catch (error) { status.textContent = error.message; }
});

function readPageMaterials() {
  const platforms = [
    { hosts: ['douyin.com'], name: '抖音', path: /^\/(video|note)\/\d+/, root: '[data-e2e="video-player"], [data-e2e="feed-active-video"], main', images: 'img' },
    { hosts: ['xiaohongshu.com'], name: '小红书', path: /^\/(explore|discovery\/item)\/[a-f0-9]+/i, root: '#noteContainer, [class*="note-detail"], main', images: '[class*="slider"] img, [class*="carousel"] img' },
    { hosts: ['pinterest.com'], name: 'Pinterest', path: /^\/pin\/[\w-]+/, root: '[data-test-id="pin-closeup"], main', images: '[data-test-id="pin-closeup-image"] img, img[data-test-id="pin-closeup-image"]' },
    { hosts: ['weibo.com'], name: '微博', path: /^\/(?:(?:\d+\/)?detail\/\d+|\d+\/[A-Za-z0-9]+)(?:\/|$)/, root: 'article, main', images: '[class*="picture"] img, img[class*="woo-picture"]' },
    { hosts: ['x.com', 'twitter.com'], name: 'X', path: /^\/[\w]+\/status\/\d+/, root: 'article[data-testid="tweet"]', images: '[data-testid="tweetPhoto"] img' },
    { hosts: ['instagram.com'], name: 'Instagram', path: /^\/(p|reel|tv)\/[\w-]+/, root: 'main article, article', images: 'img[srcset], img[alt]' },
  ];
  const platform = platforms.find(item => item.hosts.some(host => location.hostname === host || location.hostname.endsWith('.' + host)));
  if (platform && !platform.path.test(location.pathname)) return { site: platform.name, invalid: true };
  const roots = platform ? [...document.querySelectorAll(platform.root)] : [];
  const post = platform?.name === 'X' ? roots.find(root => [...root.querySelectorAll('a[href*="/status/"]')].some(link =>
    new URL(link.href).pathname.replace(/\/$/, '') === location.pathname.replace(/\/$/, ''))) || roots[0] : roots[0];
  const meta = selector => document.querySelector(selector)?.content || '';
  const cover = meta('meta[property="og:image"],meta[name="twitter:image"]');
  const title = meta('meta[property="og:title"]') || document.title || '网页素材';
  const author = platform ? meta('meta[name="author"],meta[property="article:author"],meta[name="twitter:creator"]') ||
    (platform.name === 'X' ? '@' + location.pathname.split('/')[1] : '') : '';
  const images = platform ? (post ? [...post.querySelectorAll(platform.images)] : []) : [...document.images];
  const candidates = new Map();
  function addCandidate(value, name, kind) {
    if (!value || candidates.size >= 50) return;
    try {
      const url = new URL(value, document.baseURI);
      if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password || candidates.has(url.href)) return;
      if (kind === 'video' && /\.(m3u8|mpd)(?:$|\/)/i.test(url.pathname)) return;
      candidates.set(url.href, { url: url.href, kind, name: String(name || url.pathname.split('/').pop() || '网页图片').slice(0, 100) });
    } catch {}
  }
  addCandidate(cover, platform ? title + ' · 封面' : '网页封面', 'image');
  for (const image of images) addCandidate(image.currentSrc || image.src, image.alt || image.title, 'image');
  if (platform) {
    const ogVideo = meta('meta[property="og:video:secure_url"],meta[property="og:video:url"],meta[property="og:video"]');
    const ogType = meta('meta[property="og:video:type"]');
    if (ogType === 'video/mp4' || /\.mp4(?:$|\?)/i.test(ogVideo)) addCandidate(ogVideo, title, 'video');
    for (const video of post?.querySelectorAll('video') || []) {
      addCandidate(video.poster, title + ' · 封面', 'image');
      addCandidate(video.currentSrc || video.src, title, 'video');
      for (const source of video.querySelectorAll('source[type="video/mp4"]')) addCandidate(source.src, title, 'video');
    }
    for (const script of [...document.querySelectorAll('script[type="application/ld+json"]')].slice(0, 8)) {
      if (script.textContent.length > 200000) continue;
      try {
        const data = JSON.parse(script.textContent);
        const nodes = Array.isArray(data) ? data : [data, ...(Array.isArray(data?.['@graph']) ? data['@graph'] : [])];
        for (const node of nodes.slice(0, 30)) {
          if (node?.['@type'] !== 'VideoObject' || !(node.contentUrl && /\.mp4(?:$|\?)/i.test(node.contentUrl))) continue;
          addCandidate(node.contentUrl, node.name || title, 'video');
        }
      } catch {}
    }
  }
  const promptElement = document.querySelector('meta[name="prompt"],meta[property="ai:prompt"],[data-prompt]');
  const prompt = promptElement?.content || promptElement?.dataset?.prompt || '';
  return { url: location.href, site: platform?.name || '', author: author.trim().slice(0, 120),
    prompt: String(prompt).trim().slice(0, 400), items: [...candidates.values()] };
}

scan.addEventListener('click', async () => {
  scan.disabled = true;
  batch.hidden = true;
  try {
    const tab = await sourceTab();
    const [execution] = await extension.scripting.executeScript({ target: { tabId: tab.id }, func: readPageMaterials });
    pageMaterials = execution?.result;
    if (pageMaterials?.invalid) throw new Error(`请先打开${pageMaterials.site}的具体作品，再开始采集`);
    if (!pageMaterials?.items.length) throw new Error('没有找到可直接采集的素材');
    const container = document.querySelector('#candidates');
    container.replaceChildren();
    for (const [index, item] of pageMaterials.items.entries()) {
      const label = document.createElement('label');
      const input = document.createElement('input');
      input.type = 'checkbox';
      input.name = 'candidate';
      input.value = index;
      label.append(input, document.createTextNode(`${item.kind === 'video' ? '视频 · ' : ''}${item.name}`));
      label.title = new URL(item.url).hostname;
      container.append(label);
    }
    document.querySelector('#promptOption').hidden = !pageMaterials.prompt;
    batch.elements.include_prompt.checked = false;
    batch.hidden = false;
    status.textContent = `${pageMaterials.site ? pageMaterials.site + ' · ' : ''}发现 ${pageMaterials.items.length} 项素材，每次最多可保存 20 项。`;
  } catch (error) { status.textContent = error.message; }
  finally { scan.disabled = !connection; }
});

batch.addEventListener('submit', async event => {
  event.preventDefault();
  const checked = [...batch.querySelectorAll('input[name="candidate"]:checked')];
  if (!connection || !pageMaterials || !checked.length || checked.length > 20) {
    status.textContent = '请选择 1–20 项要保存的素材';
    return;
  }
  const materials = pageMaterials;
  const items = checked.map(input => materials.items[Number(input.value)]);
  const button = batch.querySelector('button[type=submit]');
  button.disabled = true;
  scan.disabled = true;
  const prompt = batch.elements.include_prompt.checked ? pageMaterials.prompt : '';
  try {
    const origins = [...new Set(items.flatMap(item => permission(webUrl(item.url)).origins))];
    if (!await extension.permissions.request({ origins })) throw new Error('未授权读取所选图片来源');
    const failures = [];
    for (const [index, item] of items.entries()) {
      status.textContent = `正在保存 ${index + 1} / ${items.length}`;
      try {
        const response = await fetch(item.url, { credentials: 'omit', redirect: 'error', signal: AbortSignal.timeout(30000) });
        await upload(connection, await readMedia(response, item.kind), item.name, materials.url, prompt, item.kind, materials.author);
        checked[index].checked = false;
      } catch (error) { failures.push(`${item.name}：${error.message}`); }
    }
    status.textContent = `已保存 ${items.length - failures.length} 项${failures.length ? `，${failures.length} 项失败。${failures[0]}` : ''}`;
  } catch (error) { status.textContent = error.message; }
  finally { button.disabled = false; scan.disabled = !connection; }
});

action.addEventListener('click', async () => {
  action.disabled = true;
  status.textContent = '正在采集…';
  let saved = false;
  try {
    let image, title, page;
    const kind = pending?.link ? 'link' : 'image';
    if (pending?.link) {
      image = webUrl(pending.link).href;
      title = pending.title || '网页链接';
      page = pending.page;
    } else if (pending) {
      const url = webUrl(pending.image);
      if (!await extension.permissions.request(permission(url))) throw new Error('未授权读取图片来源');
      image = await readMedia(await fetch(url, { credentials: 'omit', redirect: 'error', signal: AbortSignal.timeout(30000) }));
      try { title = decodeURIComponent(url.pathname.split('/').pop()) || '网页图片'; }
      catch { title = '网页图片'; }
      page = pending.page;
    } else {
      const tab = await sourceTab();
      if (sourceTabId) await extension.tabs.update(tab.id, {active:true});
      const data = await extension.tabs.captureVisibleTab(tab.windowId, { format: 'png' });
      const [active] = await extension.tabs.query({ active: true, windowId: tab.windowId });
      if (active?.id !== tab.id || active.url !== tab.url) throw new Error('当前网页已切换，请重新采集');
      image = await readMedia(await fetch(data));
      title = (tab.title || '网页截图') + '.png';
      page = tab.url;
    }
    const name = await upload(connection, image, title, page, '', kind);
    if (captureId) await pendingStorage.remove(captureId);
    saved = true;
    status.textContent = `已保存「${name}」`;
  } catch (error) { status.textContent = error.message; }
  finally { action.disabled = saved && Boolean(captureId); }
});

async function initialize() {
  ({ connection } = await extension.storage.local.get('connection'));
  if (connection) {
    form.elements.endpoint.value = connection.endpoint;
    form.elements.token.value = connection.token;
  }
  if (captureId) {
    scan.hidden = true;
    pending = (await pendingStorage.get(captureId))[captureId];
    action.textContent = pending?.link ? '保存这个网页链接' : '保存选中的图片到项目';
    if (!pending || Date.now() - pending.created > 15 * 60 * 1000) {
      status.textContent = '采集已过期，请在网页上重新选择素材';
      action.hidden = true;
      if (pending) await pendingStorage.remove(captureId);
      return;
    }
  }
  action.disabled = !connection;
  scan.disabled = !connection;
  gestureButtons.forEach(button => { button.disabled = !connection; button.hidden = Boolean(captureId); });
  await resumeRequestedTool();
}

gestureButtons.forEach(button => button.addEventListener('click', async () => {
  try {
    await launchPageTool(button.dataset.captureTool);
  } catch (error) { status.textContent = error.message; }
}));

initialize().catch(error => { status.textContent = error.message; });
