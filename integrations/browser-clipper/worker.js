if (typeof importScripts === 'function') importScripts('shared.js', 'upload-queue.js');

const {extension, webUrl, permission, readMedia, saveMedia, pendingStorage} = NASClipper;

globalThis.NASUploadWorker = true;
extension.runtime.onMessage.addListener((request, sender, reply) => {
  if (request?.action !== 'nas-process-uploads' || sender.id !== extension.runtime.id ||
      !sender.url?.startsWith(extension.runtime.getURL(''))) return false;
  NASUploadQueue.drain().then(() => reply({ok:true}), () => reply({ok:false}));
  return true;
});
extension.runtime.onStartup.addListener(() => NASUploadQueue.drain().catch(console.error));
NASUploadQueue.drain().catch(console.error);

async function startTool(tool) {
  const [tab] = await extension.tabs.query({active:true, currentWindow:true});
  webUrl(tab?.url);
  const {connection,captureOptions} = await extension.storage.local.get(['connection','captureOptions']);
  const destination=captureOptions?.destination || (connection?'nas':'local');
  if ((destination==='nas'&&!connection) || (destination==='local'&&!await extension.permissions.contains({permissions:['downloads']}))) {
    await extension.tabs.create({url:extension.runtime.getURL(`clipper.html?tool=${tool}&tab=${tab.id}`)});
    return;
  }
  if (tool === 'batch') {
    await extension.tabs.create({url:extension.runtime.getURL('clipper.html?tool=batch&tab=' + tab.id)});
    return;
  }
  await extension.scripting.executeScript({target:{tabId:tab.id},files:['page-tools.js']});
  await extension.tabs.sendMessage(tab.id,{action:'nas-capture-tool',tool});
}

extension.commands?.onCommand.addListener(command => {
  const tool = {'collect-drag':'drag','collect-region':'region','collect-batch':'batch'}[command];
  if (tool) startTool(tool).catch(error => {
    console.error(error);
    extension.tabs.create({url:extension.runtime.getURL('clipper.html')});
  });
});

async function openCapture(input) {
  const captureId = 'pending-' + crypto.randomUUID();
  await pendingStorage.set({[captureId]: {...input, created: Date.now()}});
  await extension.tabs.create({url: extension.runtime.getURL('clipper.html?capture=' + captureId)});
}

const menus = extension.contextMenus || extension.menus;
if (menus) {
  extension.runtime.onInstalled.addListener(() => {
    menus.removeAll().then(()=>{
      menus.create({id: 'save-to-nas', title: '收集图片 · 电脑或 NAS 项目', contexts: ['image']});
      menus.create({id: 'save-link-to-nas', title: '收集链接 · 电脑或 NAS 项目', contexts: ['link']});
    }).catch(console.error);
  });
  menus.onClicked.addListener((item, tab) => {
    const page = item.frameUrl || item.pageUrl;
    if (item.menuItemId === 'save-to-nas' && item.srcUrl) {
      openCapture({image: item.srcUrl, page}).catch(console.error);
    } else if (item.menuItemId === 'save-link-to-nas' && item.linkUrl) {
      let title;
      try { title = webUrl(item.linkUrl).hostname; } catch { return; }
      openCapture({link: item.linkUrl, page: page || tab?.url, title}).catch(console.error);
    }
  });
}

function validRectangle(rect) {
  return Array.isArray(rect) && rect.length === 4 && rect.every(value => Number.isFinite(value) && value >= 0 && value <= 1)
    && rect[0] < rect[2] && rect[1] < rect[3];
}

async function cropScreenshot(data, rect) {
  const bitmap = await createImageBitmap(await (await fetch(data)).blob());
  try {
    const x = Math.floor(rect[0] * bitmap.width);
    const y = Math.floor(rect[1] * bitmap.height);
    const right = Math.ceil(rect[2] * bitmap.width);
    const bottom = Math.ceil(rect[3] * bitmap.height);
    if ((right - x) * (bottom - y) > 40_000_000) throw new Error('框选区域太大');
    const canvas = new OffscreenCanvas(right - x, bottom - y);
    canvas.getContext('2d').drawImage(bitmap, x, y, canvas.width, canvas.height, 0, 0, canvas.width, canvas.height);
    return canvas.convertToBlob({type:'image/png'});
  } finally { bitmap.close(); }
}

async function pageCapture(request, sender) {
  const tab = sender.tab;
  if (sender.frameId !== 0 || tab?.id == null) throw new Error('请在当前网页中采集');
  const page = webUrl(sender.url).href;
  const {connection,captureOptions} = await extension.storage.local.get(['connection','captureOptions']);
  const options={destination:connection?'nas':'local',...captureOptions};
  if (options.destination==='nas'&&!connection) throw new Error('请在采集扩展中连接项目，或选择保存到电脑');
  if (request.action === 'nas-save-drop') {
    const url = webUrl(request.source);
    if (!await extension.permissions.contains(permission(url))) {
      await openCapture({image:url.href, page});
      return '请在打开的采集页确认来源授权';
    }
    const media = await readMedia(await fetch(url, {credentials:'omit', redirect:'error', signal: AbortSignal.timeout(30000)}));
    const name = await saveMedia(connection, options, media, request.title || '拖入图片', page);
    return `已${options.destination==='nas'?'入库':'下载'}：${name}`;
  }
  if (!validRectangle(request.rect)) throw new Error('框选范围无效');
  const stillCurrent = async () => {
    const [active] = await extension.tabs.query({active:true, windowId:tab.windowId});
    return active?.id === tab.id && active.url === page;
  };
  if (!await stillCurrent()) throw new Error('网页已切换，请重新框选');
  const data = await extension.tabs.captureVisibleTab(tab.windowId, {format:'png'});
  if (!await stillCurrent()) throw new Error('网页已切换，请重新框选');
  const name = await saveMedia(connection, options, await cropScreenshot(data, request.rect), (tab.title || '网页') + ' · 区域截图.png', page);
  return `已${options.destination==='nas'?'入库':'下载'}：${name}`;
}

extension.runtime.onMessage.addListener((request, sender, reply) => {
  if (!['nas-save-region', 'nas-save-drop'].includes(request?.action)) return false;
  pageCapture(request, sender).then(message => reply({ok:true, message}),
    error => reply({ok:false, message:error.message || '采集失败'}));
  return true;
});
