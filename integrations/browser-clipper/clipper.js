const $ = selector => document.querySelector(selector);
const {extension,webUrl,permission,readMedia,saveMedia,pendingStorage,parseTags} = NASClipper;
const {readPageMaterials,collectionScrollStep} = NASCollector;
const parameters = new URLSearchParams(location.search);
const captureId = parameters.get('capture');
const sourceTabId = Number(parameters.get('tab')) || null;
const requestedTool = parameters.get('tool');
const workbench = Boolean(sourceTabId || captureId);
document.body.classList.toggle('workbench',workbench);
const form=$('#configuration'),batch=$('#batch'),status=$('#status');
let connection,pending,pageMaterials,sourceReference,busy=false,stopRequested=false,lastSelected=null;
let preferences={destination:'local',metadata:true,tags:[],folderId:null};
let selected=new Set();
const itemPrompts=new Map();
const itemTags=new Map();
let draftPage=null;
let commonPrompt='',promptItemUrl=null,contextLoaded=false;
const say=message=>{status.textContent=message;};
const captureError=error=>/activeTab|<all_urls>/i.test(error.message)?'网页已重新载入，请回到原网页，点击扩展图标后重新截图。':error.message;
const maximum=()=>$('#destination').value==='nas'?20:50;

async function sourceTab() {
  const tab=sourceTabId?await extension.tabs.get(sourceTabId):sourceReference || (await extension.tabs.query({active:true,currentWindow:true}))[0];
  webUrl(tab?.url);return tab;
}
function currentOptions() {
  return {destination:$('#destination').value,metadata:$('#saveMetadata').checked,
    tags:parseTags($('#tags').value),folderId:Number($('#folder').value)||null,
    folderName:$('#folder').selectedOptions[0]?.textContent || '',
    endpoint:connection?.endpoint,projectId:connection?.projectId,projectName:connection?.projectName};
}
async function remember() {
  const options=currentOptions();
  if (options.destination==='nas' && connection) {
    const saved=(await extension.storage.local.get('connection')).connection;
    if (saved?.endpoint!==connection.endpoint || saved?.token!==connection.token)
      throw new Error('其他采集窗口已更换目标项目，请重新打开此窗口。');
  }
  preferences=options;await extension.storage.local.set({captureOptions:preferences});
}
function updateDestination() {
  const nas=$('#destination').value==='nas';
  $('#nasSettings').hidden=!nas;$('#localHint').hidden=nas;$('#metadataOption').hidden=nas;
  $('#connectionDetails').open=nas&&!connection;
  updateSelection();
}
function setBusy(value,canStop=false) {
  busy=value;stopRequested=false;
  document.querySelectorAll('input,select,textarea,button').forEach(node=>{node.disabled=value;});
  $('#stop').hidden=!value||!canStop;$('#stop').disabled=false;
  if (!value) updateSelection();
}
async function grantSave(origins=[],interactive=true) {
  const request={origins:[...new Set(origins)]};
  if ($('#destination').value==='local') request.permissions=['downloads'];
  else if (!connection) throw new Error('请先连接 NAS 项目，或选择保存到电脑');
  if (request.origins.length || request.permissions?.length) {
    const granted=interactive?await extension.permissions.request(request):await extension.permissions.contains(request);
    if (!granted) throw new Error('请点击采集按钮，允许保存或读取所选素材');
  }
  await remember();
}
async function openWorkbench(tool) {
  if (workbench) return false;
  const tab=await sourceTab();
  await extension.tabs.create({url:extension.runtime.getURL(`clipper.html?tool=${tool}&tab=${tab.id}`)});
  window.close();return true;
}
async function launchPageTool(tool,interactive=true) {
  await grantSave([],interactive);
  const tab=await sourceTab();
  await extension.tabs.update(tab.id,{active:true});
  await extension.scripting.executeScript({target:{tabId:tab.id},files:['page-tools.js']});
  await extension.tabs.sendMessage(tab.id,{action:'nas-capture-tool',tool});
  if (!workbench) window.close();
  else say('已在原网页打开工具。保存位置：'+($('#destination').value==='nas'?'NAS 项目':'这台电脑'));
}
async function loadContext(candidate) {
  const response=await fetch(candidate.endpoint+'/api/capture/context',{
    headers:{Authorization:'Bearer '+candidate.token},credentials:'omit',redirect:'error',signal:AbortSignal.timeout(15000)});
  if (response.status===404) {say('旧版服务器不支持选择文件夹，将保存到项目根目录。');return null;}
  const result=await response.json();
  if (!response.ok) throw new Error(typeof result.detail==='string'?result.detail:'无法验证项目连接');
  return result;
}
function renderContext(context) {
  $('#folder').replaceChildren(new Option('项目根目录',''));
  if (context) {
    connection.projectId=context.project.id;connection.projectName=context.project.name;
    const folders=new Map(context.folders.map(folder=>[folder.id,folder]));
    for (const folder of context.folders) {
      const names=[folder.name];let parent=folders.get(folder.parent_id);const seen=new Set([folder.id]);
      while (parent&&!seen.has(parent.id)) {names.unshift(parent.name);seen.add(parent.id);parent=folders.get(parent.parent_id);}
      $('#folder').append(new Option(names.join(' / '),String(folder.id)));
    }
    $('#connectionSummary').textContent='已连接：'+context.project.name;
  } else $('#connectionSummary').textContent='已保存的 NAS 连接';
  if ([...$('#folder').options].some(option=>option.value===String(preferences.folderId))) $('#folder').value=String(preferences.folderId);
}
form.addEventListener('submit',async event=>{
  event.preventDefault();
  try {
    const url=webUrl(form.elements.endpoint.value.trim());
    if (url.pathname!=='/'||url.search||url.hash) throw new Error('请填写服务地址及端口');
    const token=form.elements.token.value.trim();
    if (!/^[A-Za-z0-9_-]{40,64}$/.test(token)) throw new Error('采集密钥格式不正确');
    if (!await extension.permissions.request(permission(url))) throw new Error('未授权访问该 NAS 地址');
    setBusy(true);const candidate={endpoint:url.origin,token};
    const context=await loadContext(candidate);
    if (connection?.token!==token||connection?.endpoint!==url.origin) preferences.folderId=null;
    connection={...candidate, projectId:context?.project.id, projectName:context?.project.name};
    renderContext(context);contextLoaded=true;
    $('#destination').value='nas';preferences=currentOptions();
    await extension.storage.local.set({connection,captureOptions:preferences});
    $('#connectionDetails').open=false;say(context?'连接成功，请选择目标文件夹后采集。':'连接已保存，当前使用项目根目录。');
  } catch(error) {say(error.message);} finally {setBusy(false);updateDestination();}
});

// Only files explicitly picked by the user. No cookies, remote fetch or URL guessing.
function socialPermalink(value) {
  const url = webUrl(value.trim());
  const host = url.hostname.replace(/^www\./, '');
  if (url.protocol !== 'https:' || url.port || value.length > 2048 || url.pathname.length > 800)
    throw new Error('请填写完整的 HTTPS 作品链接');
  const status = /^(?:\/([a-zA-Z0-9_]{1,15})|\/i\/web)\/status\/(\d{1,22})(?:\/(?:photo|video)\/\d+)?\/?$/.exec(url.pathname);
  if (status && ['x.com','twitter.com'].includes(host))
    return 'https://x.com/' + (status[1] || 'i/web') + '/status/' + status[2];
  const pin = /^\/pin\/(?:[^/]+-)?(\d{1,25})\/?$/.exec(url.pathname);
  if (pin && host === 'pinterest.com') return 'https://www.pinterest.com/pin/' + pin[1] + '/';
  const rules = [
    ['douyin.com', /^\/(?:video|note)\/\d+\/?$/],
    ['xiaohongshu.com', /^\/(?:explore|discovery\/item)\/[a-f0-9]+\/?$/i],
    ['instagram.com', /^\/(?:p|reel|tv)\/[\w-]+\/?$/],
    ['weibo.com', /^\/(?:(?:\d+\/)?detail\/\d+|\d+\/[A-Za-z0-9]+)\/?$/],
    ['m.weibo.cn', /^\/(?:detail|status|\d+)\/[A-Za-z0-9]+\/?$/],
    ['bilibili.com', /^\/video\/(?:BV[\da-zA-Z]+|av\d+)\/?$/],
    ['item.jd.com', /^\/\d+\.html$/],
  ];
  if (rules.some(([domain, path]) => domain === host && path.test(url.pathname))) return url.origin + url.pathname;
  if (['item.taobao.com','detail.tmall.com'].includes(url.hostname) && url.pathname === '/item.htm' &&
      url.searchParams.getAll('id').length === 1 && /^\d+$/.test(url.searchParams.get('id')))
    return url.origin + url.pathname + '?id=' + url.searchParams.get('id');
  throw new Error('请填写支持平台的单个作品或商品详情页完整链接');
}

const offlineForm = $('#socialImport');
const offlineNote = $('#socialNote');
function clearSocialFiles() {
  offlineForm.elements.files.value = '';
  offlineNote.textContent = '';
}
$('#destination').addEventListener('change', clearSocialFiles);
$('#folder').addEventListener('change', clearSocialFiles);
form.addEventListener('submit', clearSocialFiles);
offlineForm.elements.files.onchange = () => {
  const count = offlineForm.elements.files.files.length;
  offlineNote.textContent = count ? '已选择 '+count+' 个文件，请核对原帖和目标文件夹。' : '';
};
offlineForm.addEventListener('submit', async event => {
  event.preventDefault();
  if (busy) return;
  try {
    const inputs = offlineForm.elements;
    const page = socialPermalink(inputs.permalink.value);
    const author = inputs.author.value.trim();
    const files = [...inputs.files.files];
    const options = currentOptions();
    if (options.destination !== 'nas' || !connection) throw new Error('请先连接 NAS 项目');
    if (!files.length || files.length > 20 || files.reduce((sum,file)=>sum+file.size,0)>200*1024*1024)
      throw new Error('一次可选择 1 到 20 个文件，总共不超过 200 MB');
    const items = files.map(file => {
      const kind = /\.mp4$/i.test(file.name) ? 'video' : 'image';
      const limit = kind === 'video' ? 100 : 20;
      if (kind === 'image' && !/\.(?:jpe?g|gif|webp|png)$/i.test(file.name))
        throw new Error('请选择 JPG、PNG、GIF、WebP 或 MP4 文件');
      if (!file.size || file.size > limit*1024*1024) throw new Error(file.name+' 为空或超过 '+limit+' MB');
      return {kind,page,author,media:file.slice(0,file.size,file.type),title:file.name,
        prompt:$('#promptText').value.trim(),tags:options.tags};
    });
    setBusy(true);
    const target = {...connection};
    await grantSave();
    await NASUploadQueue.enqueue(target, options, items);
    offlineForm.reset();
    $('#uploads').open = true;
    offlineNote.textContent = '已加入上传队列，共 '+items.length+' 项。请查看上传记录。';
    NASUploadQueue.kick().catch(error=>say(error.message));
  } catch (error) { offlineNote.textContent = error.message; }
  finally { setBusy(false); }
});

function visibleItems() {
  const kind=$('#kindFilter').value;
  return (pageMaterials?.items||[]).filter(item=>kind==='all'||item.kind===kind);
}
function updateSelection() {
  $('#selectionCount').textContent=`${visibleItems().length} 项 · 已选 ${selected.size} / ${maximum()}`;
  $('#saveSelection').textContent=`保存所选素材${selected.size?'（'+selected.size+'）':''}`;
  $('#saveSelection').disabled=busy||!selected.size||selected.size>maximum();
  $('#selectVisible').textContent=`选择前 ${maximum()} 项`;
  document.querySelectorAll('.candidate').forEach(label=>{
    const checked=selected.has(label.dataset.url);label.classList.toggle('selected',checked);label.querySelector('input').checked=checked;
  });
  syncPromptSelection();
  const item=selected.size===1?pageMaterials?.items.find(row=>selected.has(row.url)):null;
  $('#generatePrompt').disabled=busy||item?.kind!=='image';
  $('#fileImport').hidden=!item||$('#destination').value!=='nas';
}
function rememberPrompt() {
  const value=$('#promptText').value.trim();
  if (promptItemUrl) itemPrompts.set(promptItemUrl,value);
  else commonPrompt=value;
  $('#copyPrompt').disabled=busy||!value;
}
function promptFor(url) {
  const pagePrompt=batch.elements.include_prompt.checked ? pageMaterials?.prompt : '';
  return itemPrompts.get(url) ?? (commonPrompt || pagePrompt || '');
}
function syncPromptSelection() {
  promptItemUrl=selected.size===1?[...selected][0]:null;
  $('#promptText').value=promptFor(promptItemUrl);
  $('#copyPrompt').disabled=busy||!$('#promptText').value.trim();
}
async function copyPrompt() {
  const field=$('#promptText');
  if (!field.value.trim()) return;
  try {
    await navigator.clipboard.writeText(field.value);
    say('提示词已复制。');
  } catch {
    field.focus();field.select();
    say('已选中提示词，可按 Ctrl+C 或 ⌘C 复制。');
  }
}
function modelSettings() {
  return {provider:$('#promptProvider').value,endpoint:$('#promptEndpoint').value.trim(),model:$('#promptModel').value.trim(),preference:$('#promptPreference').value.trim()};
}
function showModelSettings() {
  const custom=$('#promptProvider').value==='custom';$('#customModel').hidden=!custom;
  $('#promptDestination').hidden=custom;
}
async function generatePrompt() {
  const item=pageMaterials?.items.find(row=>selected.has(row.url));
  if(selected.size!==1||item?.kind!=='image') {say('请选择一张图片生成提示词');return;}
  try {
    const config=modelSettings(),origins=permission(webUrl(item.url)).origins;
    if(config.provider==='custom') {
      if(!config.model)throw new Error('请在模型设置中填写支持图片的模型名称');
      origins.push(...permission(NASPrompt.endpoint(config.endpoint)).origins);
    } else {
      if(!connection)throw new Error('请先连接 NAS 项目，或在模型设置中填写自己的模型服务');
      origins.push(...permission(webUrl(connection.endpoint)).origins);
    }
    if(!await extension.permissions.request({origins:[...new Set(origins)]}))throw new Error('未授权访问图片或所选模型服务');
    await extension.storage.local.set({promptSettings:config});
    setBusy(true);say('正在为所选图片生成提示词，请稍候…');
    const blob=await readMedia(await fetch(item.url,{credentials:'omit',redirect:'error',signal:AbortSignal.timeout(30000)}));
    const prompt=await NASPrompt.generate(blob,{...config,apiKey:$('#promptKey').value.trim()},connection);
    itemPrompts.set(item.url,prompt);promptItemUrl=item.url;$('#promptText').value=prompt;
    say('提示词已生成，仅关联「'+item.name+'」。请检查并修改后再保存素材。');
  }catch(error){say(error.message);}finally{setBusy(false);}
}
function renderCandidates() {
  const container=$('#candidates');container.replaceChildren();
  const visible=visibleItems();
  for (const item of visible) {
    const card=document.createElement('div');card.className='candidate';card.dataset.url=item.url;
    const label=document.createElement('label');label.className='candidate-choice';
    const input=document.createElement('input');input.type='checkbox';input.name='candidate';input.value=item.url;input.checked=selected.has(item.url);
    input.disabled=busy;
    input.setAttribute('aria-label','选择 '+item.name);
    input.addEventListener('click',event=>{
      const target=input.checked;let affected=[item];
      const first=visible.findIndex(row=>row.url===lastSelected),last=visible.indexOf(item);
      if (event.shiftKey&&first>=0) affected=visible.slice(Math.min(first,last),Math.max(first,last)+1);
      for (const row of affected) {if(target) selected.add(row.url);else selected.delete(row.url);}
      lastSelected=item.url;updateSelection();
      if(selected.size>maximum()) say(`已选 ${selected.size} 项，每次最多保存 ${maximum()} 项，请减少选择。`);
    });
    label.append(input);
    const src=item.kind==='video'?item.poster:item.url;
    if(src) {
      const img=document.createElement('img');img.src=src;img.alt='';img.loading='lazy';img.decoding='async';img.referrerPolicy='no-referrer';
      img.addEventListener('error',()=>{img.classList.add('failed');const empty=document.createElement('span');empty.className='placeholder';empty.textContent='预览不可用';img.after(empty);},{once:true});
      label.append(img);
    } else {const empty=document.createElement('span');empty.className='placeholder';empty.textContent='视频';label.append(empty);}
    const name=document.createElement('span');name.className='name';name.textContent=item.name;name.title=item.name;
    const kind=document.createElement('span');kind.className='type';kind.textContent=({image:'图片',video:'视频',svg:'SVG'}[item.kind]||'素材')+' · '+new URL(item.url).hostname;
    label.append(name,kind);
    const tagLabel=document.createElement('label');tagLabel.className='candidate-tags';tagLabel.textContent='此项追加标签';
    const tags=document.createElement('textarea');tags.rows=1;tags.maxLength=900;
    tags.setAttribute('aria-label',item.name+' 的追加标签');tags.placeholder='多个标签用逗号分隔';
    tags.value=itemTags.get(item.url)||'';tags.disabled=busy;
    tags.addEventListener('input',()=>{
      if (tags.value.trim()) itemTags.set(item.url,tags.value);
      else itemTags.delete(item.url);
    });
    tagLabel.append(tags);card.append(label,tagLabel);container.append(card);
  }
  updateSelection();
}
async function collect(tab,merge=false) {
  if (draftPage!==tab.url) {
    itemTags.clear();itemPrompts.clear();
    if (draftPage!==null) {commonPrompt='';batch.elements.include_prompt.checked=false;}
    draftPage=tab.url;
  }
  if(!merge) {
    pageMaterials=null;selected.clear();lastSelected=null;$('#promptOption').hidden=true;renderCandidates();
  }
  const current=await extension.tabs.get(tab.id);if(current.url!==tab.url) throw new Error('网页已切换，请重新扫描');
  const [{result}]=await extension.scripting.executeScript({target:{tabId:tab.id},func:readPageMaterials});
  if(result?.invalid) throw new Error(`请打开${result.site}的具体作品后再采集`);
  if(result?.unavailable) {
    if(!merge||result.discardPrevious||pageMaterials?.url!==result.url) {
      pageMaterials=result;selected.clear();lastSelected=null;$('#promptOption').hidden=true;renderCandidates();
    }
    if ($('#destination').value==='nas' && result.site) {
      const field = offlineForm.elements.permalink;
      if (!field.value && !offlineForm.elements.files.files.length) {
        try { field.value = socialPermalink(tab.url); } catch {}
      }
      $('#socialFiles').open = true;
    }
    throw new Error(result.reason || '当前作品尚未加载，请稍后重新扫描');
  }
  if (!result||result.url!==tab.url) throw new Error('网页已切换，请重新扫描');
  if (merge&&pageMaterials?.url===result.url) {
    const unique=new Map(pageMaterials.items.map(item=>[item.url,item]));
    for(const item of result.items) if(unique.size<500) unique.set(item.url,item);
    result.items=[...unique.values()];
  }
  pageMaterials=result;$('#promptOption').hidden=!result.prompt;batch.hidden=false;renderCandidates();
}
async function scanPage() {
  if(await openWorkbench('batch')) return;
  setBusy(true);
  try {selected.clear();lastSelected=null;await collect(await sourceTab());say(`发现 ${pageMaterials.items.length} 项素材。可筛选、连续选择或继续滚动收集。`);}
  catch(error){say(error.message);}finally{setBusy(false);}
}
async function autoScroll() {
  setBusy(true,true);let tab,initial,own;
  const execute=async(action,position=null)=>{
    const [{result}]=await extension.scripting.executeScript({target:{tabId:tab.id},func:collectionScrollStep,args:[action,tab.url,position]});
    if(!result)throw new Error('网页已切换或无法访问，请重新打开采集工具');
    return result;
  };
  try {
    own=await extension.tabs.getCurrent();tab=await sourceTab();
    await extension.tabs.update(tab.id,{active:true});initial=await execute('begin');
    let position=initial,stalled=0;
    for(let step=0;step<30&&!stopRequested;step++) {
      const [active]=await extension.tabs.query({active:true,windowId:tab.windowId});
      if(active?.id!==tab.id||position.cancelled) {stopRequested=true;break;}
      await collect(tab,true);
      say(`已收集 ${pageMaterials.items.length} 项 · 正在滚动 ${step+1} / 30 屏`);
      if(pageMaterials.items.length>=500) break;
      const next=await execute('scroll',{x:initial.x,y:position.y+Math.max(150,position.viewport*.85)});
      await new Promise(resolve=>setTimeout(resolve,650));
      position=await execute('position');
      stalled=Math.abs(position.y-next.y)<1&&position.y+position.viewport>=position.height?stalled+1:0;
      if(stalled>=2) {await collect(tab,true);break;}
    }
    say(`${stopRequested?'已停止':'收集完成'}，共 ${pageMaterials.items.length} 项。只收集当前网页已加载的公开素材。`);
  } catch(error){say(error.message);}finally{
    if(initial) await execute('restore',initial).catch(()=>{});
    if(own&&tab){const [active]=await extension.tabs.query({active:true,windowId:tab.windowId});if(active?.id===tab.id)await extension.tabs.update(own.id,{active:true});}
    setBusy(false);
  }
}
const uploadStates = {queued:'等待上传', reading:'准备素材', sending:'正在上传', saved:'已入库',
  failed:'失败', unknown:'待核对', cancelled:'已取消'};
let recordsRender = 0;
async function refreshUploads() {
  const render = ++recordsRender;
  let rows;
  try { rows = await NASUploadQueue.list(); }
  catch {
    if (render === recordsRender) {
      $('#uploadEmpty').hidden = false;
      $('#uploadEmpty').textContent = '无法读取本机上传记录，请检查浏览器存储权限。';
    }
    return 0;
  }
  if (render !== recordsRender) return;
  const active = rows.filter(row => ['queued','reading','sending'].includes(row.status)).length;
  $('#uploadCount').textContent = active ? '（处理中 '+active+'）' : rows.length ? '（'+rows.length+'）' : '';
  $('#uploadEmpty').textContent = '还没有上传记录。';
  $('#uploadEmpty').hidden = rows.length > 0;
  const nodes = rows.map(row => {
    const li = document.createElement('li'); li.className = 'upload-row';
    const name = document.createElement('strong'); name.textContent = row.title;
    const state = document.createElement('span'); state.dataset.status = row.status;
    state.textContent = uploadStates[row.status];
    const dest = document.createElement('span'); dest.className = 'upload-path';
    const project = row.project || (row.projectId ? '项目 #'+row.projectId : '已连接的项目');
    dest.textContent = [row.endpoint, project, row.folder || (row.folderId ? '文件夹 #'+row.folderId : '项目根目录')].join(' · ');
    li.append(name, state, dest);
    if (row.message) {
      const note = document.createElement('span'); note.className = 'upload-note';
      note.textContent = row.message; li.append(note);
    }
    if (['queued','reading'].includes(row.status)) {
      const cancel = document.createElement('button'); cancel.type = 'button'; cancel.textContent = '取消';
      cancel.onclick = () => NASUploadQueue.cancel(row.id).then(refreshUploads).catch(error=>say(error.message));
      li.append(cancel);
    } else if (row.projectId && ['saved','unknown'].includes(row.status)) {
      const url = new URL(webUrl(row.endpoint).origin);
      const params = new URLSearchParams({project:String(row.projectId)});
      if (row.folderId) params.set('folder',String(row.folderId));
      const actions=document.createElement('span');actions.className='upload-links';
      function appendLink(label) {
        url.hash='project?'+params;
        const link=document.createElement('a');link.href=url.href;link.textContent=label;
        link.target='_blank';link.rel='noopener noreferrer';actions.append(link);
      }
      if (row.status==='saved' && row.assetId) {
        params.set('asset',String(row.assetId));appendLink('查看素材');params.delete('asset');
      }
      appendLink(row.folderId ? '打开目标文件夹' : '打开项目');li.append(actions);
    }
    return li;
  });
  $('#uploadList').replaceChildren(...nodes);
  return active;
}
const uploadUpdates = new BroadcastChannel('nas-upload-records');
uploadUpdates.onmessage = () => refreshUploads().catch(error=>say(error.message));
$('#uploads').addEventListener('toggle', () => {
  if ($('#uploads').open) refreshUploads().catch(error=>say(error.message));
});

function fileSourceUrl(value) {
  const url=new URL(value);
  // PhotoSwipe opens or closes a viewer within the same mobile Weibo post.
  if (url.hostname==='m.weibo.cn' && /^#&?gid=\d+&pid=\d+$/.test(url.hash)) url.hash='';
  return url.href;
}
let submitting = false;
async function saveSelection(event, file=null) {
  event.preventDefault();
  if (submitting || busy) return;
  const items=pageMaterials?.items.filter(item=>selected.has(item.url))||[];
  if(!items.length||items.length>maximum()) {say(`请选择 1–${maximum()} 项素材`);return;}
  submitting = true;
  setBusy(true);
  try {
    const options=currentOptions(),target=connection&&{...connection},materials=pageMaterials;
    if (file) {
      if (options.destination!=='nas' || items.length!==1) throw new Error('请选择一项素材和目标 NAS 项目。');
      const kind=items[0].kind;
      const formats=kind==='video'?/\.mp4$/i:kind==='svg'?/\.svg$/i:/\.(?:jpe?g|png|gif|webp|svg)$/i;
      const limit=kind==='video'?100:20;
      if (!formats.test(file.name)) throw new Error('所选文件格式与这项素材不符。');
      if (!file.size || file.size>limit*1024*1024) throw new Error('请选择非空且不超过 '+limit+' MB 的文件。');
      if (fileSourceUrl((await sourceTab()).url)!==fileSourceUrl(materials.url)) throw new Error('来源网页已切换，请重新扫描。');
    }
    const batchItems=items.map(item=>{
      try {
        const tags=parseTags([...options.tags,itemTags.get(item.url)||''].join('，'));
        return {...item,tags,prompt:promptFor(item.url)};
      } catch(error) {throw new Error(item.name+'：'+error.message);}
    });
    const origins=file?[]:batchItems.flatMap(item=>permission(webUrl(item.url)).origins);
    await grantSave(origins);
    if(await openWorkbench('batch')) return;
    if (options.destination==='nas') {
      setBusy(true);
      await NASUploadQueue.enqueue(target, options, batchItems.map(item => ({
        ...(file ? {media:file.slice(0,file.size,file.type),title:file.name} : {url:item.url,title:item.name}),
        kind:item.kind, page:materials.sourceUrl || materials.url,
        prompt:item.prompt, tags:item.tags, author:materials.author,
      })));
      items.forEach(item=>selected.delete(item.url));
      $('#uploads').open=true;
      say('已加入上传队列，共 '+items.length+' 项。');
      NASUploadQueue.kick().catch(error=>say(error.message));
      return;
    }
    setBusy(true,true);const failures=[];let saved=0;
    for(const [index,item] of batchItems.entries()) {
      if(stopRequested) break;
      say(`正在保存 ${index+1} / ${items.length}：${item.name}`);
      try {
        const response=await fetch(item.url,{credentials:'omit',redirect:'error',signal:AbortSignal.timeout(30000)});
        const media=await readMedia(response,item.kind);
        await saveMedia(target,{...options,tags:item.tags},media,item.name,materials.url,item.prompt,item.kind,materials.author);
        selected.delete(item.url);saved++;
      } catch(error){failures.push(`${item.name}：${error.message}`);}
    }
    say(`${stopRequested?'已停止。':''}已完成 ${saved} 项${failures.length?'，失败 '+failures.length+' 项。\n'+failures.join('\n'):''}。${options.destination==='local'?'可在浏览器下载记录中打开文件。':''}`);
  }catch(error){say(error.message);}finally{submitting=false;setBusy(false);}
}
async function captureVisibleOrPending(interactive=true) {
  try {
    await grantSave(pending?.image?permission(webUrl(pending.image)).origins:[],interactive);
    if(!pending&&await openWorkbench('visible')) return;
    const options=currentOptions();setBusy(true);say('正在保存…');
    let media,title,page,kind='image';
    if(pending?.link) {media=webUrl(pending.link).href;title=pending.title||'网页链接';page=pending.page;kind='link';}
    else if(pending?.image) {
      const url=webUrl(pending.image);media=await readMedia(await fetch(url,{credentials:'omit',redirect:'error',signal:AbortSignal.timeout(30000)}));
      title=decodeURIComponent(url.pathname.split('/').pop()||'网页图片');page=pending.page;
    } else {
      const tab=await sourceTab();await extension.tabs.update(tab.id,{active:true});
      const data=await extension.tabs.captureVisibleTab(tab.windowId,{format:'png'});
      const [active]=await extension.tabs.query({active:true,windowId:tab.windowId});
      if(active?.id!==tab.id||active.url!==tab.url) throw new Error('网页已切换，请重新截图');
      media=await readMedia(await fetch(data));title=(tab.title||'网页截图')+'.png';page=tab.url;
    }
    const name=await saveMedia(connection,options,media,title,page,$('#promptText').value.trim(),kind);
    if(captureId){await pendingStorage.remove(captureId);$('#capture').hidden=true;}
    say('已保存「'+name+'」');
  }catch(error){say(captureError(error));}finally{setBusy(false);}
}
async function fullPage(interactive=true) {
  let source,own;
  try {
    await grantSave([],interactive);if(await openWorkbench('full')) return;
    own=await extension.tabs.getCurrent();source=await sourceTab();const options=currentOptions();
    setBusy(true);say('正在准备整页截图，请保持原网页打开；按 Esc 可取消。');
    const image=await NASCapture.captureFullPage(source,say,()=>stopRequested);
    const name=await saveMedia(connection,options,image,(source.title||'网页')+' · 整页.png',source.url,$('#promptText').value.trim());
    say('已保存「'+name+'」。网页滚动位置与固定元素已恢复。');
  } catch(error){say(captureError(error));} finally {
    if(own&&source){const [active]=await extension.tabs.query({active:true,windowId:source.windowId});if(active?.id===source.id)await extension.tabs.update(own.id,{active:true});}
    setBusy(false);
  }
}
$('#destination').addEventListener('change',async()=>{
  updateDestination();
  try {
    if($('#destination').value==='nas'&&connection&&!contextLoaded){renderContext(await loadContext(connection));contextLoaded=true;}
    await remember();
  }catch(error){say(error.message);}
});
for(const id of ['#tags','#folder','#saveMetadata']) $(id).addEventListener('change',()=>remember().catch(error=>say(error.message)));
$('#kindFilter').addEventListener('change',renderCandidates);
$('#thumbnailSize').addEventListener('input',()=>$('#candidates').style.setProperty('--thumbnail-size',$('#thumbnailSize').value+'px'));
$('#selectVisible').addEventListener('click',()=>{selected=new Set(visibleItems().slice(0,maximum()).map(item=>item.url));updateSelection();});
$('#clearSelection').addEventListener('click',()=>{selected.clear();lastSelected=null;updateSelection();});
$('#stop').addEventListener('click',()=>{stopRequested=true;say('正在停止，当前素材完成后会结束。');});
$('#scan').addEventListener('click',()=>scanPage().catch(error=>say(error.message)));
$('#autoScroll').addEventListener('click',autoScroll);
$('#capture').addEventListener('click',captureVisibleOrPending);
$('#fullPage').addEventListener('click',fullPage);
$('#generatePrompt').addEventListener('click',generatePrompt);
$('#promptText').addEventListener('input',rememberPrompt);
$('#copyPrompt').addEventListener('click',copyPrompt);
batch.elements.include_prompt.addEventListener('change',syncPromptSelection);
for(const id of ['#promptProvider','#promptEndpoint','#promptModel','#promptPreference'])$(id).addEventListener('change',()=>{
  showModelSettings();extension.storage.local.set({promptSettings:modelSettings()}).catch(error=>say(error.message));
});
let fileChoice=null;
$('#chooseFile').addEventListener('click',()=>{
  const item=pageMaterials?.items.find(row=>selected.has(row.url));
  if (busy || selected.size!==1 || !item || $('#destination').value!=='nas') return;
  fileChoice={item:item.url,page:pageMaterials.url,connection,folder:$('#folder').value};
  const input=$('#mediaFile');
  input.value='';input.accept=item.kind==='video'?'.mp4':item.kind==='svg'?'.svg':'.jpg,.jpeg,.png,.gif,.webp,.svg';
  input.click();
});
$('#mediaFile').addEventListener('change',event=>{
  const input=event.currentTarget,file=input.files[0],choice=fileChoice;
  fileChoice=null;input.value='';
  if (!file) return;
  if (!choice || selected.size!==1 || !selected.has(choice.item) || choice.page!==pageMaterials?.url ||
      connection!==choice.connection || choice.folder!==$('#folder').value) {
    say('素材或目标已切换，请重新选择对应文件。');return;
  }
  saveSelection(event,file);
});
batch.addEventListener('submit',saveSelection);
document.querySelectorAll('[data-capture-tool]').forEach(button=>button.addEventListener('click',()=>launchPageTool(button.dataset.captureTool).catch(error=>say(error.message))));

async function initialize() {
  refreshUploads().then(active => active && NASUploadQueue.kick()).catch(error=>say(error.message));
  const saved=await extension.storage.local.get(['connection','captureOptions','promptSettings']);connection=saved.connection;
  preferences={...preferences,destination:connection?'nas':'local',...saved.captureOptions};
  if ((preferences.endpoint && preferences.endpoint !== connection?.endpoint) ||
      (preferences.projectId && connection?.projectId && preferences.projectId !== connection.projectId)) preferences.folderId=null;
  $('#destination').value=preferences.destination;$('#saveMetadata').checked=preferences.metadata!==false;$('#tags').value=(preferences.tags||[]).join('，');
  const model=saved.promptSettings||{};
  $('#promptProvider').value=model.provider==='custom'?'custom':'nas';$('#promptEndpoint').value=model.endpoint||'';$('#promptModel').value=model.model||'';$('#promptPreference').value=model.preference||'';showModelSettings();
  if(!workbench) sourceReference=(await extension.tabs.query({active:true,currentWindow:true}))[0];
  if(connection){form.elements.endpoint.value=connection.endpoint;form.elements.token.value=connection.token;
    if(preferences.destination==='nas')try{renderContext(await loadContext(connection));contextLoaded=true;}catch(error){say(error.message);}}
  updateDestination();
  if(captureId){
    pending=(await pendingStorage.get(captureId))[captureId];
    for(const node of document.querySelectorAll('#scan,#fullPage,[data-capture-tool]'))node.hidden=true;
    if(!pending||Date.now()-pending.created>15*60*1000){say('采集已过期，请重新选择素材');$('#capture').hidden=true;if(pending)await pendingStorage.remove(captureId);return;}
    $('#capture').textContent=pending.link?'保存选中的链接':'保存选中的图片';return;
  }
  if(requestedTool==='batch') await scanPage();
  else if(requestedTool&&['drag','region','visible','full'].includes(requestedTool)) {
    const granted=preferences.destination==='nas'?Boolean(connection):await extension.permissions.contains({permissions:['downloads']});
    if(!granted){say('首次保存请点击对应采集按钮，允许保存到电脑；也可连接 NAS 项目。');return;}
    if(requestedTool==='full')await fullPage(false);else if(requestedTool==='visible')await captureVisibleOrPending(false);else await launchPageTool(requestedTool,false);
  }
}
initialize().catch(error=>say(error.message));
