const $ = selector => document.querySelector(selector);
const {extension,webUrl,permission,readMedia,saveMedia,pendingStorage,parseTags} = NASClipper;
const {readPageMaterials,collectionScrollStep} = NASCollector;
const parameters = new URLSearchParams(location.search);
const captureId = parameters.get('capture');
const sourceTabId = Number(parameters.get('tab')) || null;
const requestedTool = parameters.get('tool');
const repairId = Number(parameters.get('repair')) || null;
const workbench = Boolean(sourceTabId || captureId || repairId);
document.body.classList.toggle('workbench',workbench);
const form=$('#configuration'),batch=$('#batch'),status=$('#status');
let connection,pending,pageMaterials,sourceReference,busy=false,stopRequested=false,lastSelected=null;
let preferences={destination:'local',metadata:true,tags:[],folderId:null};
let selected=new Set(),reviewOnly=false,otherConnections=[],uploadHistory=[];
const targetWarning=$('#targetWarning'),folderPicker=$('#folder');
const staleWindow='其他采集窗口已更换目标，请重新打开此窗口。';
const missingFolder='原目标文件夹已不可用，请重新选择。';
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
  if ($('#destination').value==='nas' && connection) {
    if (!contextLoaded) throw new Error('项目尚未验证，请刷新文件夹或重新连接。');
    if (folderPicker.value==='missing') throw new Error(missingFolder);
  }
  return {destination:$('#destination').value,metadata:$('#saveMetadata').checked,
    tags:parseTags($('#tags').value),folderId:contextLoaded && folderPicker.value!=='missing' ?
      Number(folderPicker.value)||null : preferences.folderId,
    folderName:folderPicker.selectedOptions[0]?.textContent || '',
    endpoint:connection?.endpoint,projectId:connection?.projectId,projectName:connection?.projectName};
}
// Keep the active target usable by keyboard shortcuts and profiles saved before 0.8.6.
async function writeTargets(changes) {
  return navigator.locks.request('nas-capture-projects',async()=>{
    const saved=await extension.storage.local.get(['connection','otherConnections','captureOptions']);
    const previous=saved.otherConnections||[];
    if (saved.connection?.endpoint!==connection?.endpoint || saved.connection?.token!==connection?.token ||
        previous.length!==otherConnections.length || previous.some((row,i)=>row.endpoint!==otherConnections[i].endpoint ||
          row.token!==otherConnections[i].token || row.folderId!==otherConnections[i].folderId) ||
        (saved.captureOptions?.folderId||null)!==(preferences.folderId||null)) throw new Error(staleWindow);
    await extension.storage.local.set(changes);
    if ('connection' in changes) connection=changes.connection;
    if ('otherConnections' in changes) otherConnections=changes.otherConnections;
    if ('captureOptions' in changes) preferences=changes.captureOptions;
  });
}
async function remember() {
  await writeTargets({captureOptions:currentOptions()});
  if (status.textContent===missingFolder && folderPicker.value!=='missing') say('已更新目标文件夹。');
  showWarning();
  updateHistory();
}
function showWarning() {
  targetWarning.textContent=!connection?'':!contextLoaded?'请刷新文件夹或重新连接此项目。':
    folderPicker.value==='missing'?missingFolder:'';
  targetWarning.hidden=!targetWarning.textContent;
}
function updateDestination() {
  const nas=$('#destination').value==='nas';
  $('#useOriginal').hidden=!nas || !recoveryLink;
  $('#nasSettings').hidden=!nas;$('#localHint').hidden=nas;$('#metadataOption').hidden=nas;
  $('#connectionDetails').open=nas&&!connection&&!otherConnections.length;
  renderProjects();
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
  if (response.status===404 && !candidate.projectId) {say('旧版服务器不支持选择文件夹，将保存到项目根目录。');return null;}
  const result=await response.json();
  if (!response.ok) throw new Error(typeof result.detail==='string'?result.detail:'无法验证项目连接');
  if (candidate.projectId && candidate.projectId!==result.project.id) throw new Error('返回的项目与原项目不符，请重新连接。');
  return result;
}
function folderPath(folder, folders) {
  const names=[folder.name];let parent=folders.get(folder.parent_id);const seen=new Set([folder.id]);
  while (parent&&!seen.has(parent.id)) {names.unshift(parent.name);seen.add(parent.id);parent=folders.get(parent.parent_id);}
  return names.join(' / ');
}
function renderContext(context) {
  $('#folder').replaceChildren(new Option('项目根目录',''));
  if (context) {
    const folders=new Map(context.folders.map(folder=>[folder.id,folder]));
    for (const folder of context.folders) {
      $('#folder').append(new Option(folderPath(folder,folders),String(folder.id)));
    }
  }
  if (preferences.folderId) {
    folderPicker.value=String(preferences.folderId);
    if (folderPicker.selectedIndex<0) {
      const missing=new Option('请选择新的文件夹','missing');
      missing.disabled=true;folderPicker.append(missing);folderPicker.value='missing';
    }
  }
  contextLoaded=true;
  showWarning();
}
function savedProjects() {
  return connection?[{...connection,folderId:preferences.folderId},...otherConnections]:otherConnections;
}
function sameProject(a,b) {
  return a.endpoint===b.endpoint && (a.token===b.token || (a.projectId && a.projectId===b.projectId));
}
function renderProjects() {
  const projects=savedProjects(),picker=$('#targetProject'),list=$('#savedProjects');
  $('#projectPicker').hidden=!projects.length;
  $('#refreshProject').hidden=!connection;
  $('#folderLabel').hidden=!contextLoaded;
  $('#connectionSummary').textContent=projects.length?'添加或管理项目':'连接 NAS 项目';
  picker.replaceChildren();list.replaceChildren();
  if (!connection) picker.append(new Option('请选择已连接的项目',''));
  for (const [index,project] of projects.entries()) {
    const label=(project.projectName || '旧版项目')+' · '+project.endpoint;
    picker.append(new Option(label,String(index)));
    const item=document.createElement('li'),button=document.createElement('button');
    button.type='button';button.textContent='移除';button.setAttribute('aria-label','移除 '+label);
    button.onclick=async()=>{
      if (busy || !confirm('移除此浏览器中的「'+label+'」连接？尚未上传的任务需要重新采集。')) return;
      setBusy(true);
      try {
        const changes={otherConnections:otherConnections.filter(row=>!sameProject(row,project))};
        if (connection && sameProject(connection,project)) {
          Object.assign(changes,{connection:null,captureOptions:{destination:'nas',metadata:preferences.metadata,
            tags:preferences.tags,folderId:null}});
        }
        await writeTargets(changes);
        if (!connection) {contextLoaded=false;clearSocialFiles();folderPicker.replaceChildren();}
        updateDestination();say('已移除此浏览器上的项目连接。');
      } catch(error) {say(error.message);} finally {setBusy(false);}
    };
    item.append(label,button);list.append(item);
  }
  showWarning();
}
async function activateProject(candidate) {
  const context=await loadContext(candidate);
  const project={endpoint:candidate.endpoint,token:candidate.token,projectId:context?.project.id,projectName:context?.project.name};
  const saved=savedProjects(),previous=saved.find(row=>sameProject(row,project));
  const folderId=previous?.folderId||null;
  const options={destination:'nas',metadata:$('#saveMetadata').checked,tags:parseTags($('#tags').value),
    endpoint:project.endpoint,projectId:project.projectId,projectName:project.projectName,folderId,
    folderName:context?.folders.find(row=>row.id===folderId)?.name || ''};
  await writeTargets({connection:project,otherConnections:saved.filter(row=>!sameProject(row,project)),captureOptions:options});
  clearSocialFiles();form.elements.endpoint.value=connection.endpoint;form.elements.token.value='';
  $('#destination').value='nas';renderContext(context);updateDestination();
  say(!targetWarning.hidden?missingFolder:'连接成功，目标项目为「'+(project.projectName||project.endpoint)+'」。');
}
async function chooseProject(candidate) {
  if (!candidate || busy) return;
  setBusy(true);
  try {await activateProject(candidate);}
  catch (error) {
    if (connection && sameProject(candidate,connection)) contextLoaded=false;
    renderProjects();say(error.message);
  } finally {setBusy(false);}
}
$('#targetProject').addEventListener('change',event=>{
  if (event.target.value!=='') chooseProject(savedProjects()[Number(event.target.value)]);
});
$('#refreshProject').addEventListener('click',()=>chooseProject(connection));
form.addEventListener('submit',async event=>{
  event.preventDefault();
  try {
    const url=webUrl(form.elements.endpoint.value.trim());
    if (url.pathname!=='/'||url.search||url.hash) throw new Error('请填写服务地址及端口');
    const token=form.elements.token.value.trim();
    if (!/^[A-Za-z0-9_-]{40,64}$/.test(token)) throw new Error('采集密钥格式不正确');
    if (!await extension.permissions.request(permission(url))) throw new Error('未授权访问该 NAS 地址');
    setBusy(true);await activateProject({endpoint:url.origin,token});
  } catch(error) {say(error.message);} finally {setBusy(false);}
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
    if (linkedSource) {
      let current;
      try {current=socialPermalink((await sourceTab()).url);} catch {}
      if (current!==linkedSource || page!==linkedSource) {
        resetPreviousSource('');
        throw new Error('原网页已关闭或切换了作品，请核对链接并重新选取文件。');
      }
    }
    await grantSave();
    await NASUploadQueue.enqueue(target, options, items);
    offlineForm.reset();linkedSource='';
    $('#uploads').open = true;
    offlineNote.textContent = '已加入上传队列，共 '+items.length+' 项。请查看上传记录。';
    NASUploadQueue.kick().catch(error=>say(error.message));
  } catch (error) { offlineNote.textContent = error.message; }
  finally { setBusy(false); }
});

function visibleItems() {
  const kind=$('#kindFilter').value;
  return (pageMaterials?.items||[]).filter(item=>reviewOnly ? selected.has(item.url) : kind==='all'||item.kind===kind);
}
function targetHistory() {
  const result=new Map();
  if (!contextLoaded || !connection?.projectId || folderPicker.value==='missing' || $('#destination').value!=='nas') return result;
  const folderId=Number(folderPicker.value)||null;
  for (const row of uploadHistory) {
    if (!row.sourceKey || row.projectId!==connection.projectId || row.endpoint!==connection.endpoint ||
        folderId!==row.folderId || ['failed','cancelled'].includes(row.status) || result.has(row.sourceKey)) continue;
    result.set(row.sourceKey,row.status);
  }
  return result;
}
function updateHistory() {
  const seen=targetHistory();
  let matches=0;
  for (const badge of document.querySelectorAll('.candidate .receipt')) {
    const state=seen.get(badge.dataset.source);
    badge.hidden=!state;
    badge.dataset.state=state||'';
    badge.textContent=state?'同网址 · '+uploadStates[state]:'';
    if (state) matches++;
  }
  $('#selectNew').hidden=$('#historyHint').hidden=reviewOnly || !matches;
}
function updateSelection() {
  $('#selectionCount').textContent=`${visibleItems().length} 项 · 已选 ${selected.size} / ${maximum()}`;
  $('#saveSelection').textContent=`保存所选素材${selected.size?'（'+selected.size+'）':''}`;
  $('#saveSelection').disabled=busy||!selected.size||selected.size>maximum();
  const remaining=maximum()-selected.size;
  const available=visibleItems().filter(row=>!selected.has(row.url)).length;
  $('#selectVisible').disabled=busy || !available || remaining<=0;
  $('#selectVisible').hidden=reviewOnly;
  $('#selectVisible').textContent=available>remaining && remaining>0?'再选前 '+remaining+' 项':'选取当前结果';
  $('#kindFilter').disabled=busy||reviewOnly;
  $('#reviewSelection').disabled=busy||!selected.size;
  $('#reviewSelection').textContent=reviewOnly?'返回筛选':'查看已选';
  $('#reviewSelection').setAttribute('aria-pressed',String(reviewOnly));
  updateHistory();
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
  if (!selected.size) reviewOnly=false;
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
      lastSelected=item.url;if(reviewOnly) renderCandidates();else updateSelection();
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
    const receipt=document.createElement('span');receipt.className='receipt';
    receipt.dataset.source=item.sourceKey||'';receipt.hidden=true;
    label.append(name,kind,receipt);
    const tagLabel=document.createElement('label');tagLabel.className='candidate-tags';tagLabel.textContent='此项追加标签';
    const tags=document.createElement('textarea');tags.rows=1;tags.maxLength=900;
    tags.setAttribute('aria-label',item.name+' 的追加标签');tags.placeholder='用逗号分隔';
    tags.value=itemTags.get(item.url)||'';tags.disabled=busy;
    tags.addEventListener('input',()=>{
      if (tags.value.trim()) itemTags.set(item.url,tags.value);
      else itemTags.delete(item.url);
    });
    tagLabel.append(tags);card.append(label,tagLabel);container.append(card);
  }
  updateSelection();
}
// Keep recovery inside this workbench. Only explicit clicks revisit the source
// tab or read it again. Never persist a redirected login URL, a cookie or a query token.
let recoveryLink='', linkedSource='';
const recovery=$('#scanRecovery');
function clearCandidates() {
  pageMaterials=null;selected.clear();lastSelected=null;$('#promptOption').hidden=true;
  renderCandidates();batch.hidden=true;
}
function offerRecovery(message,tab,blocked=false) {
  clearCandidates();
  recoveryLink='';
  if (tab) try {recoveryLink=socialPermalink(tab.url);} catch {}
  $('#scanProblem').textContent=message;
  $('#scanHelp').textContent=blocked ?
    '请在原网页自行完成登录或关闭提示，确认作品可见后，回到这里重新检查。扩展不会读取登录信息。' :
    '请确认原标签页显示的是目标作品。若浏览器已收回页面访问权限，请在原网页重新点击扩展图标。';
  $('#useOriginal').hidden=!recoveryLink || $('#destination').value!=='nas';
  recovery.hidden=false;$('#scan').hidden=true;
}
$('#backToSource').onclick=async()=>{
  try {await extension.tabs.update(sourceTabId,{active:true});}
  catch {say('原标签页已关闭，请重新打开作品并点击扩展图标。');}
};
$('#retryScan').onclick=()=>scanPage().catch(error=>say(error.message));
$('#useOriginal').onclick=()=>{
  if (!recoveryLink || busy) return;
  const inputs=offlineForm.elements;
  if (inputs.permalink.value!==recoveryLink) {
    if ((inputs.author.value || inputs.files.files.length || inputs.permalink.value) &&
        !confirm('改用当前作品链接？这会清除上次填写的作者及已选文件。')) return;
    offlineForm.reset();clearSocialFiles();
  }
  inputs.permalink.value=recoveryLink;
  linkedSource=recoveryLink;
  $('#socialFiles').open=true;
  offlineNote.textContent='已填入作品链接。请只选择这个作品中你有权使用的文件。';
  inputs.files.focus();
};
offlineForm.elements.permalink.addEventListener('input',()=>{
  if (linkedSource) {linkedSource='';clearSocialFiles();offlineForm.elements.author.value='';}
});
function resetPreviousSource(value) {
  if (!linkedSource) return;
  try {if (socialPermalink(value)===linkedSource) return;} catch {}
  linkedSource='';offlineForm.reset();clearSocialFiles();
}
async function readSource(tab) {
  const current=await extension.tabs.get(tab.id);
  if(current.url!==tab.url) throw new Error('网页已切换，请重新扫描');
  const [frame]=await extension.scripting.executeScript({target:{tabId:tab.id},func:readPageMaterials});
  if (!frame?.result || (frame.result.url && frame.result.url!==tab.url))
    throw new Error('网页已切换，请重新扫描');
  return frame.result;
}
async function collect(tab,merge=false) {
  if (draftPage!==tab.url) {
    itemTags.clear();itemPrompts.clear();
    if (draftPage!==null) {commonPrompt='';batch.elements.include_prompt.checked=false;}
    draftPage=tab.url;
  }
  resetPreviousSource(tab.url);
  if(!merge) clearCandidates();
  const result=await readSource(tab);
  if(result.invalid) throw new Error(`请打开${result.site}的具体作品后再采集`);
  if(result.unavailable || (result.site && !result.items.length)) {
    const problem=result.reason || '没有可直接保存的图片或 MP4 视频。';
    offerRecovery(problem,tab,result.blocked);
    throw new Error(problem);
  }
  if (merge&&pageMaterials?.url===result.url) {
    const unique=new Map(pageMaterials.items.map(item=>[item.url,item]));
    for(const item of result.items) if(unique.size<500) unique.set(item.url,item);
    result.items=[...unique.values()];
  }
  await Promise.all(result.items.map(async row=>{row.sourceKey??=await NASUploadQueue.sourceKey(row.url);}));
  if ((await extension.tabs.get(tab.id)).url!==tab.url) throw new Error('网页已切换，请重新扫描');
  recovery.hidden=true;$('#scan').hidden=false;recoveryLink='';
  pageMaterials=result;$('#promptOption').hidden=!result.prompt;batch.hidden=false;renderCandidates();
}
async function scanPage() {
  if(await openWorkbench('batch')) return;
  if (busy) return;
  setBusy(true);
  recovery.hidden=true;clearCandidates();
  try {
    await collect(await sourceTab());
    say(`发现 ${pageMaterials.items.length} 项素材。可筛选、连续选择或继续滚动收集。`);
  } catch(error) {
    if (recovery.hidden) offerRecovery(error.message.startsWith('请打开')?error.message:'无法读取当前页面，请检查原标签页。');
    say($('#scanProblem').textContent);
  } finally {setBusy(false);}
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
  } catch(error){if (recovery.hidden) offerRecovery('网页滚动中断，请检查原网页。');say($('#scanProblem').textContent);}finally{
    if(initial) await execute('restore',initial).catch(()=>{});
    if(own&&tab){const [active]=await extension.tabs.query({active:true,windowId:tab.windowId});if(active?.id===tab.id)await extension.tabs.update(own.id,{active:true});}
    setBusy(false);
  }
}
const uploadStates = {queued:'等待上传', reading:'准备素材', sending:'正在上传', saved:'已入库',
  failed:'失败', unknown:'待核对', cancelled:'已取消'};
const queueNote = $('#queueNote');
function canRepair(row) { return Boolean(row?.status==='failed' && row.repair && row.batch); }
function failedBatch(row) {
  return uploadHistory.filter(entry=>canRepair(entry) && entry.batch===row.batch).reverse();
}
function uploadPath(row) {
  const project = row.project || (row.projectId ? '项目 #'+row.projectId : '已连接的项目');
  return [row.endpoint, project, row.folder || (row.folderId ? '文件夹 #'+row.folderId : '项目根目录')].join(' · ');
}
function mediaPattern(kind) {
  return kind==='video'?/\.mp4$/i:kind==='svg'?/\.svg$/i:/\.(?:jpe?g|png|gif|webp|svg)$/i;
}
function validateMedia(kind,file) {
  const limit=kind==='video'?100:20;
  if (!mediaPattern(kind).test(file.name)) throw new Error('所选文件格式与这项素材不符。');
  if (!file.size || file.size>limit*1024*1024) throw new Error('请选择非空且不超过 '+limit+' MB 的文件。');
}

const repairDialog=$('#repairDialog'), repairFiles=$('#repairFiles'), repairSend=$('#repairSend');
let repairs=[], repairing=false;
function repairMessage(message, error=false) {
  $('#repairNote').textContent=message;
  $('#repairNote').dataset.error=String(error);
}
function validatePairing() {
  repairSend.disabled=true;
  repairSend.textContent='确认补传';
  if (repairing) return;
  const files=[...repairFiles.files];
  if (files.length>20 || files.reduce((sum,file)=>sum+file.size,0)>200*1024*1024)
    return repairMessage('请重新选择，最多 20 个文件、共 200 MB。',true);
  const pairs=repairs.filter(({select})=>select.value!=='').map(({row,select})=>({row,file:files[Number(select.value)]}));
  if (!pairs.length) return repairMessage(files.length?'没有配对项，请在对应素材旁选择本机文件。':'保留原项目、目录、来源、作者、标签和提示词。');
  if (new Set(pairs.map(pair=>pair.file)).size!==pairs.length)
    return repairMessage('同一文件只能配对一次，请调整选择。',true);
  try {for (const {row,file} of pairs) validateMedia(row.kind,file);}
  catch (error) {return repairMessage(error.message,true);}
  repairMessage('已配对 '+pairs.length+' / '+repairs.length+' 项'+(files.length>pairs.length?'，另有 '+(files.length-pairs.length)+' 个文件未使用。':'。'));
  repairSend.textContent='确认补传（'+pairs.length+'）';
  repairSend.disabled=false;
  return pairs;
}
repairFiles.onchange=()=>{
  const files=[...repairFiles.files].slice(0,20);
  const normalize=name=>name.normalize('NFC').toLowerCase();
  for (const {row,select} of repairs) {
    select.replaceChildren(new Option('暂不补传',''));
    const matches=[];
    files.forEach((file,index)=>{
      if (!mediaPattern(row.kind).test(file.name)) return;
      select.append(new Option((index+1)+' · '+file.name,String(index)));
      if (normalize(file.name)===normalize(row.repair.filename)) matches.push(index);
    });
    if (matches.length===1 && repairs.filter(item=>normalize(item.row.repair.filename)===normalize(row.repair.filename)).length===1)
      select.value=String(matches[0]);
  }
  validatePairing();
};
async function openRepair(row) {
  if (!workbench) {
    // Opening a native file chooser can dismiss the action popup.
    await extension.tabs.create({url:extension.runtime.getURL('clipper.html?repair='+row.id)});
    return;
  }
  if (!canRepair(row) || !await NASUploadQueue.repairTarget(row))
    throw new Error('原采集连接已移除或更换，请在原项目中重新采集。');
  $('#repairTarget').textContent=uploadPath(row);
  $('#repairSource').textContent=[row.repair.page,row.repair.author].filter(Boolean).join(' · ');
  repairs=failedBatch(row).map((item,index)=>{
    const label=document.createElement('label');label.className='repair-row';
    const name=document.createElement('span'), detail=document.createElement('small');
    name.textContent=(index+1)+' · '+item.title;
    const metadata=[item.repair.filename===item.title?'':item.repair.filename,
      item.repair.tags.join('、'),item.repair.prompt].filter(Boolean);
    detail.textContent=metadata.length?'\n'+metadata.join('\n'):'';
    name.append(detail);
    const select=document.createElement('select');
    select.setAttribute('aria-label','为第 '+(index+1)+' 项 '+item.title+' 选择本机文件');
    select.append(new Option('暂不补传',''));select.onchange=validatePairing;
    label.append(name,select);
    return {row:item,label,select};
  });
  $('#repairRows').replaceChildren(...repairs.map(item=>item.label));
  validatePairing();
  repairDialog.showModal();
}
$('#repairClose').onclick=()=>repairDialog.close();
repairDialog.oncancel=event=>{if (repairing) event.preventDefault();};
repairDialog.onclose=()=>{
  repairs=[];repairFiles.value='';
  $('#repairRows').replaceChildren();
  $('#repairSource').textContent=$('#repairTarget').textContent='';
};
$('#repairForm').onsubmit=async event=>{
  event.preventDefault();
  const pairs=validatePairing();
  if (!pairs) return;
  repairing=true;
  const controls=repairDialog.querySelectorAll('button,input,select');
  controls.forEach(node=>{node.disabled=true;});
  try {
    const row=pairs[0].row;
    const target=await NASUploadQueue.repairTarget(row);
    if (!target) throw new Error('原采集连接已移除或更换，请重新采集。');
    const context=await loadContext(target);
    if (context?.project.id!==row.projectId) throw new Error('原项目已失效，请重新采集。');
    if (row.folderId) {
      const folders=new Map(context.folders.map(folder=>[folder.id,folder]));
      const folder=folders.get(row.folderId);
      if (!folder || (row.folder && row.folder!==folderPath(folder,folders)))
        throw new Error('原文件夹已变更，请确认保存位置后重新采集。');
    }
    await NASUploadQueue.replaceFiles(pairs);
    repairDialog.close();
    $('#problems').checked=false;
    queueNote.textContent='已将 '+pairs.length+' 项加入原目标队列。';
    NASUploadQueue.kick().catch(error=>{queueNote.textContent=error.message;});
  } catch (error) {repairMessage(error.message,true);}
  finally {
    controls.forEach(node=>{node.disabled=false;});
    repairing=false;
  }
};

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
  uploadHistory=rows;updateHistory();
  const active = rows.filter(row => ['queued','reading','sending'].includes(row.status)).length;
  const problems=rows.filter(row=>['failed','unknown'].includes(row.status));
  const counts=[active?'处理中 '+active:'',problems.length?'需处理 '+problems.length:''].filter(Boolean);
  $('#uploadCount').textContent = rows.length?'（'+(counts.join(' · ')||rows.length)+'）':'';
  $('#problemsLabel').hidden=!problems.length;
  $('#repairHint').hidden=!problems.some(canRepair);
  const displayedBatches=new Set();
  if (!problems.length) $('#problems').checked=false;
  $('#uploadEmpty').textContent = '还没有上传记录。';
  $('#uploadEmpty').hidden = rows.length > 0;
  const nodes = ($('#problems').checked?problems:rows).map(row => {
    const li = document.createElement('li'); li.className = 'upload-row';
    const name = document.createElement('strong'); name.textContent = row.title;
    const state = document.createElement('span'); state.dataset.status = row.status;
    state.textContent = uploadStates[row.status];
    const dest = document.createElement('span'); dest.className = 'upload-path';
    dest.textContent = uploadPath(row);
    li.append(name, state, dest);
    if (row.message) {
      const note = document.createElement('span'); note.className = 'upload-note';
      note.textContent = row.message; li.append(note);
    }
    if (['queued','reading'].includes(row.status)) {
      const cancel = document.createElement('button'); cancel.type = 'button'; cancel.textContent = '取消';
      cancel.onclick = () => NASUploadQueue.cancel(row.id).then(refreshUploads).catch(error=>say(error.message));
      li.append(cancel);
    } else if (canRepair(row)) {
      const actions=document.createElement('span');actions.className='upload-links';
      if (!displayedBatches.has(row.batch)) {
        displayedBatches.add(row.batch);
        const repair=document.createElement('button');
        const count=failedBatch(row).length;
        repair.type='button';repair.className='repair';
        repair.textContent=count>1?'补传本批失败项（'+count+'）':'用本机原件补传';
        repair.onclick=()=>openRepair(row).catch(error=>{queueNote.textContent=error.message;});
        actions.append(repair);
      }
      const discard=document.createElement('button');
      discard.type='button';discard.className='discard';
      discard.textContent='放弃此项';
      discard.onclick=()=>{
        if (confirm('清除此项的补传信息？此操作不会删除本机原件。'))
          NASUploadQueue.discard(row).catch(error=>{queueNote.textContent=error.message;});
      };
      actions.append(discard);li.append(actions);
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
$('#problems').onchange=()=>refreshUploads().catch(error=>say(error.message));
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
      validateMedia(kind,file);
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
    if (materials.site && !file) {
      // Permission prompts can outlive the post, and a login modal may return
      // without changing the tab's URL. Re-check before enqueueing any links.
      try {
        const tab=await sourceTab();
        if (fileSourceUrl(tab.url)!==fileSourceUrl(materials.url)) throw new Error();
        const latest=await readSource(tab);
        if (latest.unavailable || latest.invalid || !latest.items?.length ||
            latest.site!==materials.site || (await extension.tabs.get(tab.id)).url!==tab.url) {
          offerRecovery(latest.reason || '作品已不可用，请重新检查。',tab,latest.blocked);
          throw new Error();
        }
      } catch {
        if (recovery.hidden) offerRecovery('原网页已切换或无法访问，请重新检查。');
        throw new Error($('#scanProblem').textContent);
      }
    }
    if (options.destination==='nas') {
      setBusy(true);
      await NASUploadQueue.enqueue(target, options, batchItems.map(item => ({
        ...(file ? {media:file.slice(0,file.size,file.type),title:file.name} : {url:item.url,title:item.name}),
        kind:item.kind, page:materials.sourceUrl || materials.url,
        prompt:item.prompt, tags:item.tags, author:materials.author,
      })));
      items.forEach(item=>selected.delete(item.url));
      if (reviewOnly) renderCandidates();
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
  }catch(error){say(error.message);}finally{if (reviewOnly) renderCandidates();submitting=false;setBusy(false);}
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
    if($('#destination').value==='nas'&&connection&&!contextLoaded) return await chooseProject(connection);
    await remember();
  }catch(error){say(error.message);}
});
for(const id of ['#tags','#folder','#saveMetadata']) $(id).addEventListener('change',()=>remember().catch(error=>say(error.message)));
$('#kindFilter').addEventListener('change',renderCandidates);
$('#thumbnailSize').addEventListener('input',()=>$('#candidates').style.setProperty('--thumbnail-size',$('#thumbnailSize').value+'px'));
function selectCandidates(newOnly) {
  const seen=newOnly ? targetHistory() : new Map();
  if (newOnly) selected.clear();
  for (const row of visibleItems()) {
    if (selected.size>=maximum()) break;
    if (!seen.has(row.sourceKey)) selected.add(row.url);
  }
  lastSelected=null;updateSelection();
}
$('#selectVisible').addEventListener('click',()=>selectCandidates(false));
$('#selectNew').addEventListener('click',()=>selectCandidates(true));
$('#reviewSelection').addEventListener('click',()=>{reviewOnly=!reviewOnly;lastSelected=null;renderCandidates();});
$('#clearSelection').addEventListener('click',()=>{
  selected.clear();lastSelected=null;if (reviewOnly) renderCandidates();else updateSelection();
});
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
  const saved=await extension.storage.local.get(['connection','otherConnections','captureOptions','promptSettings']);connection=saved.connection;
  otherConnections=saved.otherConnections||[];
  preferences={...preferences,destination:connection?'nas':'local',...saved.captureOptions};
  if ((preferences.endpoint && preferences.endpoint !== connection?.endpoint) ||
      (preferences.projectId && connection?.projectId && preferences.projectId !== connection.projectId)) preferences.folderId=null;
  $('#destination').value=preferences.destination;$('#saveMetadata').checked=preferences.metadata!==false;$('#tags').value=(preferences.tags||[]).join('，');
  const model=saved.promptSettings||{};
  $('#promptProvider').value=model.provider==='custom'?'custom':'nas';$('#promptEndpoint').value=model.endpoint||'';$('#promptModel').value=model.model||'';$('#promptPreference').value=model.preference||'';showModelSettings();
  if(!workbench) sourceReference=(await extension.tabs.query({active:true,currentWindow:true}))[0];
  if(connection){form.elements.endpoint.value=connection.endpoint;
    if(preferences.destination==='nas')try{setBusy(true);const context=await loadContext(connection);
      if(context){connection.projectId=context.project.id;connection.projectName=context.project.name;}
      renderContext(context);
    }catch(error){say(error.message);}finally{setBusy(false);}}
  updateDestination();
  if (repairId) {
    $('#uploads').open=true;
    await refreshUploads();
    try {await openRepair(uploadHistory.find(row=>row.id===repairId));}
    catch(error) {queueNote.textContent=error.message;}
    return;
  }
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
