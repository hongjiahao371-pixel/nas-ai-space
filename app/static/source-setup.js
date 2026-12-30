// First use and later additions share the same explicit selection and submission path.
function createSourceSetup() {
  const home = $('#onboardingPanel'), modal = $('#libraryModal'), sheet = $('#sourcePicker');
  const status = $('#sourceStatus'), ai = $('#sourceAiModal'), aiForm = $('#sourceAiForm');
  const sources = () => state.libraries.filter(x => !x.is_system);
  const active = row => ['pending','running'].includes(row.last_discovery?.status);
  const system = row => row.is_system;
  const problem = row => !system(row) && !active(row) && (
    row.last_discovery?.incomplete || ['failed','cancelled'].includes(row.last_discovery?.status) ||
    (!row.last_scan_at && !row.last_discovery && !Number(row.file_count)));
  const dismissKey = () => 'nasAiOnboardingDismissed:'+state.user?.id;
  const folderIcon = '<svg class="source-folder" viewBox="0 0 48 48" aria-hidden="true"><path fill="#91b6ff" d="M4 12a4 4 0 0 1 4-4h12l5 5h15a4 4 0 0 1 4 4v20H4z"/><rect x="3" y="16" width="42" height="24" rx="4" fill="#417bf2"/></svg>';
  const action = (key, text, cls='text-button') =>
    `<button type="button" class="${cls}" data-source-action="${key}">${esc(text)}</button>`;
  let owner, ready = false, awaiting = false, homePicker, picker, poll, recentRequest = 0;
  const submitting = new Set();
  let showDiscoveryNote = false;
  function leaveLibrary() { showDiscoveryNote = false; }

  function authChanged() {
    if (owner === state.user && state.authReady) return;
    clearTimeout(poll);
    owner = state.authReady ? state.user : null;
    ready = false;
    recentRequest++;
    state.libraries = [];
    submitting.clear();
    leaveLibrary();
    if (picker) closeModal(modal);
    closeModal(ai);
    aiForm.elements.library_id.replaceChildren();
    homePicker = picker = null;
    home.hidden = status.hidden = $('#globalScan').hidden = true;
    $('#view-home').classList.remove('first-use');
    for (const el of [home,status,$('#libraryCards'),$('#dailyFiles'),$('#dailyProjects'),$('#dailyReviews'),$('#homeAiSummary'),$('#homeDataSummary')]) el.replaceChildren();
  }

  function firstRun() {
    localStorage.removeItem(dismissKey());
    localStorage.removeItem('nasAiOnboardingDismissed');
  }

  function dismissal() {
    if (homePicker) homePicker.retryPending=false;
    localStorage.setItem(dismissKey(),'1');
    renderFirst();
    recent();
  }

  function renderFirst() {
    if (homePicker?.retryPending) return;
    const show = ready && isAdmin() && state.user?.id && !sources().length &&
      !state.libraries.some(x => Number(x.file_count)) &&
      localStorage.getItem(dismissKey()) !== '1' && localStorage.getItem('nasAiOnboardingDismissed') !== '1';
    home.hidden = !show;
    $('#view-home').classList.toggle('first-use',Boolean(show));
    if (!show) {
      homePicker = null;
      home.replaceChildren();
    } else if (!homePicker) {
      homePicker = newPicker(home, true);
    }
  }

  function openPicker() {
    if (!isAdmin() || picker || awaiting) return;
    picker = newPicker(sheet,false);
    openModal(modal);
  }

  function closePicker() {
    picker = null;
    sheet.replaceChildren();
  }

  function newPicker(host, first) {
    const selected = new Map(), tree = [], expanded = new Set();
    let busy = false, message = '', mode = 'loading', editing = false;
    const session = {added:[]};
    const current = () => session === (first ? homePicker : picker);
    const contains = (parent,child) => parent === child || child.startsWith(parent.replace(/\/$/,'') + '/');
    const includes = (xs, path) => xs.some(item => contains(item.path,path));
    const conflict = path => state.libraries.some(x => contains(x.path,path) || contains(path,x.path));
    const checked = path => includes([...selected.values()],path);
    const label = node => node.friendly_name || node.name;
    const button = (cmd,title,cls='text-button',disabled=false) =>
      `<button type="button" data-pick="${cmd}" class="${cls}" ${disabled || busy ? 'disabled':''}>${esc(title)}</button>`;

    async function browse(parent,offset=0,query=parent?.filter || '') {
      const page = parent || session;
      if (page.loading) return;
      page.loading = true;
      page.retry = {offset,query};
      page.error = '';
      if (parent && !offset) {
        // Results from another filter must not be offered on failure or while searching.
        parent.children = [];
        parent.more = null;
        for (const path of expanded) if (path !== parent.path && contains(parent.path,path)) expanded.delete(path);
      }
      render();
      try {
        const params = new URLSearchParams({path:parent?.path || '',offset});
        if (query) params.set('q',query);
        const data = await api('/api/libraries/folders?'+params);
        if (!current()) return;
        const nodes = parent ? (parent.children ??= []) : tree;
        if (!offset) nodes.length = 0;
        const seen = new Set(nodes.map(row=>row.path));
        for (const f of data.folders) {
          if (seen.has(f.path)) continue;
          nodes.push({...f, trail:parent ? parent.trail+' / '+f.name : label(f)});
        }
        page.more = data.next_offset;
        page.filter = page.term = query;
        if (parent && (query || nodes.length > 8 || page.more!=null)) page.searchable=true;
        if (!parent) mode = tree.length === 1 && first && tree[0].readable !== false ? 'quick' : 'choose';
      } catch(error) {
        page.error = error.message;
        if (!parent) mode = 'choose';
      } finally {
        page.loading = false;
        if (current()) render();
      }
    }

    function toggle(node,on,redraw=true) {
      if (on) {
        if (conflict(node.path) || node.readable === false || checked(node.path)) return;
        for (const k of selected.keys()) if (contains(node.path,k)) selected.delete(k);
        selected.set(node.path,{...node, display:label(node).slice(0,80)});
      } else selected.delete(node.path);
      if (!selected.size) editing=false;
      message = '';
      if (redraw) render();
    }

    // Selecting a filtered batch must never widen a previously chosen subfolder.
    function available(node) {
      return node.children.filter(child => child.readable !== false && !conflict(child.path) &&
        !checked(child.path) && ![...selected.keys()].some(k=>contains(child.path,k)));
    }

    function searchRow(node,id) {
      if (!node.searchable) return '';
      const pending = node.loading || busy;
      const candidates = node.filter && !pending && !node.error ? available(node) : [];
      return `<div class="source-filter">
        <input type="search" data-find-folder="${id}" autocomplete="off" maxlength="255"
         placeholder="搜索本层文件夹" aria-label="在${esc(label(node))}中查找子文件夹"
         value="${esc(node.term || '')}" ${pending?'disabled':''}>
        ${button('find-'+id,'搜索','text-button',pending)}
        ${node.filter || node.error ? button('clear-'+id,'清除','text-button',pending) : ''}
        ${candidates.length>1?button('batch-'+id,'勾选下方 '+candidates.length+' 个可选文件夹','text-button',node.term.trim()!==node.filter):''}
      </div>`;
    }

    let visible;
    function folderRows(nodes,depth=0) {
      return nodes.map(node => {
        const id = visible.push(node)-1;
        const existing = includes(state.libraries,node.path), blocked = conflict(node.path);
        const inherited = checked(node.path) && !selected.has(node.path);
        const unavailable = node.readable === false;
        const open = expanded.has(node.path);
        const hint = unavailable?'不可读取':existing?'已包含':blocked?'含已有来源':inherited?'随上级选中':'';
        return `<div class="source-row" style="--indent:${Math.min(4,depth)}">
          <label><input type="checkbox" data-folder="${id}" ${blocked||unavailable||inherited||busy?'disabled':''} ${checked(node.path)?'checked':''}>
          <span title="${esc(node.trail)}">${esc(label(node))}</span></label>
          ${hint?`<small>${hint}</small>`:''}
          ${unavailable||existing?'':button('expand-'+id,open?'收起':'展开')}</div>
          ${open ? `<div class="source-children">${searchRow(node,id)}${folderRows(node.children || [],depth+1)}
            ${node.loading?'<small>正在读取…</small>':node.error?`<small>${esc(node.error)} ${button('retry-'+id,'重试')}</small>`:
              node.more!=null?button('more-'+id,'更多文件夹'):node.children?.length?'':node.filter?'<small>本层没有匹配项，请更换关键词。</small>':'<small>没有子文件夹，可勾选当前目录。</small>'}</div>`:''}`;
      }).join('');
    }

    function render() {
      const scroll = host.querySelector('.source-tree')?.scrollTop || 0;
      const chosenScroll = host.querySelector('.source-selection')?.scrollTop || 0;
      const rename = host.contains(document.activeElement) ? document.activeElement.dataset.rename : null;
      const cursor = rename!=null ? document.activeElement.selectionStart : null;
      const quick = mode === 'quick', root = tree[0];
      visible = [];
      let content, title;
      if (mode === 'loading') {
        title = '正在检查资料位置';
        content = '<p>只查看已授权的文件夹。</p>';
      } else if (quick) {
        title = '确认扫描范围';
        content = `<p>已带入安装时授权的目录。扫描后就能按文件名查找，AI 分析可稍后开启。</p>
          <div class="source-root"><div>${folderIcon}<div><b>${esc(label(root))}</b><small>只读扫描 · 原件保留在原处</small></div><span>可读取</span></div>
          <footer><small>包含所有子文件夹</small>${button('partial','只选部分文件夹 ›')}</footer></div>`;
      } else if (!tree.length || tree.every(n=>n.readable===false)) {
        title = '还没有可读取的资料目录';
        content = `<p>${esc(session.error || '请在 NAS 上检查文件夹是否已挂载，并授予应用读取目录的权限。')}</p>
          <details><summary>使用 Docker 安装？</summary><p>确认 NAS_LIBRARY_PATH 指向已有文件夹，映射到 /library 后重建应用容器。这里不会访问未授权的 NAS 目录。</p></details>`;
      } else {
        title = '选择要加入素材库的文件夹';
        const chosen = [...selected.values()];
        content = `<p>勾选目录会包含其子文件夹，展开只用于浏览。</p>
          <div class="source-tree">${folderRows(tree)}</div>
          ${chosen.length?`<div class="source-summary">
            <b>已选 ${chosen.length} 个文件夹</b>
            ${button('edit',editing?'完成改名':'修改显示名称')}
          </div>
          <div class="source-selection" ${editing?'':'hidden'}>${chosen.map((node,i)=>`<div><div>${esc(node.trail)}</div>
            <label>显示名称<input type="text" data-rename="${i}" required maxlength="80" value="${esc(node.display)}" ${busy?'disabled':''}></label>
            ${button('remove-'+i,'移除')}</div>`).join('')}</div>
            ${editing?'':`<div class="source-tags">${chosen.map((node,i)=>`<button type="button"
              title="${esc(node.trail)}" aria-label="移除 ${esc(node.trail)}"
              data-pick="untag-${i}" ${busy?'disabled':''}>${esc(node.display || node.trail)} <span>×</span></button>`).join('')}</div>`}`:
            '<small>尚未选择文件夹，不会自动扫描根目录。</small>'}`;
      }
      const noDirs = !tree.length || tree.every(n=>n.readable===false);
      const labelSave = quick ? '扫描整个目录' :
        (session.retryPending ? '重试添加' : '扫描所选文件夹') + (selected.size?'（'+selected.size+'）':'');
      host.innerHTML = `<span class="eyebrow">${first?'首次使用 · 管理员已就绪':'资料来源'}</span>
        <h2>${title}</h2>${content}
        ${noDirs?'':`<p class="source-note">${quick?'':'原件不会移动或改名。'}成员的访问权限单独设置。</p>`}
        <div class="source-message" role="status">${esc(message)}</div>
        <footer class="source-actions">
        ${session.added.length && !session.reloadOnly ? button('done','查看已添加的素材') : button('cancel',first?'稍后再说':'取消')}
        ${session.reloadOnly?button('reload','重新检查','primary'):mode==='loading'?'':noDirs?button('check','重新检查','primary'):
          button('save',busy?'正在添加…':labelSave,'primary',!quick&&!selected.size)}
        </footer>`;
      const box=host.querySelector('.source-tree');
      if (box) box.scrollTop=scroll;
      const selection = host.querySelector('.source-selection');
      if (selection) selection.scrollTop=chosenScroll;
      if (rename!=null && !busy) {
        const field = host.querySelector(`[data-rename="${rename}"]`);
        field?.focus({preventScroll:true});
        field?.setSelectionRange(cursor,cursor);
      }
      for (const el of host.querySelectorAll('[data-folder]')) {
        const path = visible[Number(el.dataset.folder)].path;
        el.indeterminate = !el.checked && [...selected.keys()].some(k=>contains(path,k));
      }
    }

    async function save() {
      if (busy || awaiting || !current() || !isAdmin()) return;
      const batch = mode==='quick' ? [{...tree[0],display:label(tree[0]).slice(0,80)}] : [...selected.values()];
      if (!batch.length) return;
      const invalid=batch.findIndex(x=>!x.display.trim());
      if (invalid>=0) {
        editing=true;
        message='请填写显示名称';
        render();
        host.querySelector(`[data-rename="${invalid}"]`)?.focus();
        return;
      }
      message='';
      const user = state.user, created = session.added, failed = [];
      busy = awaiting = true;
      render();
      try {
        for (const folder of batch) {
          if (user !== state.user || !state.authReady) break;
          try {
            const row = await api('/api/libraries',{method:'POST',body:JSON.stringify({name:folder.display.trim(),path:folder.path})});
            created.push(row.id);
            selected.delete(folder.path);
            if (user === state.user && state.authReady) await discover(row.id);
          } catch(error) { failed.push(folder.trail+' · '+error.message); }
        }
        if (user !== state.user || !state.authReady) return;
        session.retryPending = selected.size > 0 && failed.length > 0;
        if (failed.length && (session.retryPending || !created.length)) {
          message=(created.length?'已添加 '+created.length+' 个文件夹。':'')+failed.join('。');
        }
        if (created.length && !first && current() && !selected.size) closeModal(modal);
        const wasHere = first ? $('#view-home').classList.contains('active') : !picker || current();
        const loadedOk = await loadLibraries();
        if (!loadedOk && created.length && current() && user===state.user) {
          message='已添加文件夹，刷新来源失败。请重新检查扫描状态。';
          session.reloadOnly=true;
        }
        if (!loadedOk || user !== state.user) return;
        if (failed.length && !message) toast(failed.join('。'),true);
        if (created.length && wasHere && !session.retryPending) enterLibrary(created,true);
      } finally {
        busy = awaiting = false;
        if (current()) render();
      }
    }
    host.oninput = event => {
      if (event.target.hasAttribute('data-find-folder')) {
        const index = event.target.dataset.findFolder, node=visible[Number(index)];
        node.term=event.target.value;
        const batch = host.querySelector(`[data-pick="batch-${index}"]`);
        if (batch) batch.disabled=node.term.trim()!==node.filter;
      }
      if (event.target.hasAttribute('data-rename')) {
        [...selected.values()][Number(event.target.dataset.rename)].display=event.target.value;
        if (message==='请填写显示名称' && [...selected.values()].every(x=>x.display.trim())) {
          message='';
          host.querySelector('.source-message').textContent='';
        }
      }
    };
    host.onkeydown = event => {
      const key=event.target.dataset.findFolder;
      if (key!=null && event.key==='Enter' && !event.isComposing) {
        event.preventDefault();
        host.querySelector(`[data-pick="find-${key}"]`)?.click();
      }
    };
    host.onchange = event => {
      if (event.target.hasAttribute('data-folder') && !busy) {
        const i=event.target.dataset.folder;
        toggle(visible[Number(i)],event.target.checked);
        host.querySelector(`[data-folder="${i}"]`)?.focus({preventScroll:true});
      }
    };
    host.onclick = async event => {
      const btn=event.target.closest('[data-pick]');
      if (!btn || busy) return;
      const [cmd,index]=btn.dataset.pick.split('-');
      const node=visible[Number(index)];
      if (cmd==='cancel') return first ? dismissal() : closeModal(modal);
      if (cmd==='save') return save();
      if (cmd==='done') {
        session.retryPending=false;
        if (first) renderFirst();
        else closeModal(modal);
        return enterLibrary(session.added,true);
      }
      if (cmd==='edit') {
        editing=!editing;
        render();
        if (editing) host.querySelector('[data-rename]')?.focus();
        return;
      }
      if (cmd==='find' || cmd==='clear') return browse(node,0,cmd==='clear'?'':(node.term || '').trim());
      if (cmd==='retry') return browse(node,node.retry.offset,node.retry.query);
      if (cmd==='batch' && node.filter && node.term.trim()===node.filter && !node.loading && !node.error) {
        for (const folder of available(node)) toggle(folder,true,false);
        return render();
      }
      if (cmd==='check') return browse();
      if (cmd==='reload') {
        if (!await loadLibraries()) return;
        session.reloadOnly=false;
        message='';
        if (session.retryPending) return render();
        if (!first && current()) closeModal(modal);
        return enterLibrary(session.added,true);
      }
      if (cmd==='remove' || cmd==='untag') return toggle([...selected.values()][Number(index)],false);
      if (cmd==='more') return browse(node,node.more || 0);
      if (cmd==='partial') {
        mode='choose';
        expanded.add(tree[0].path);
        return browse(tree[0]);
      }
      if (cmd==='expand') {
        if (expanded.has(node.path)) expanded.delete(node.path);
        else {
          expanded.add(node.path);
          if (!node.children && !node.loading) return browse(node);
        }
        render();
      }
    };
    browse();
    return session;
  }

  function enterLibrary(ids, added = false, favorites = false) {
    showDiscoveryNote=added;
    $('#librarySource').value = ids.length===1 ? String(ids[0]) : '';
    for (const name of ['libraryKind','libraryStatus','libraryTag']) $('#'+name).value='';
    $('#libraryFavorite').checked = favorites;
    restoreMediaValues('library');
    $('#libraryCriteria').open=false;
    renderLibTrees();
    showView('library');
  }

  async function discover(id) {
    if (submitting.has(id)) return;
    submitting.add(id);
    try { return await api('/api/libraries/'+id+'/discover',{method:'POST'}); }
    finally { submitting.delete(id); }
  }

  async function scan(rows) {
    const user = state.user;
    const errors=[];
    for (const row of rows) {
      if (user!==state.user || !isAdmin()) return;
      if (active(row) || submitting.has(row.id)) continue;
      try { await discover(row.id); }
      catch(error) { errors.push(row.name+' · '+error.message); }
    }
    if (user !== state.user) return;
    await loadLibraries();
    if (errors.length) toast(errors.join('。'),true);
    else if (rows.length>1) toast('已检查 '+rows.length+' 个来源的扫描任务');
    if ($('#view-library').classList.contains('active')) await loadLibraryFiles(true);
  }

  function schedule() {
    clearTimeout(poll);
    if (isAdmin() && sources().some(active)) poll=setTimeout(async()=>{
      if (document.hidden) return schedule();
      const before=sources().filter(active).map(x=>x.id);
      if (!await loadLibraries()) return schedule();
      if (sources().some(x=>before.includes(x.id) && !active(x))) {
        if ($('#view-library').classList.contains('active')) await loadLibraryFiles(true);
        if ($('#view-home').classList.contains('active')) recent();
      }
    },2200);
  }

  function unavailable() {
    if (!isAdmin()) {
      $('#libraryCards').textContent='暂时无法获取资料来源，请稍后重试。';
      return;
    }
    const retry = '暂时无法获取资料来源。'+action('reload','重新检查');
    $('#libraryCards').innerHTML = retry;
    status.hidden=false;
    status.innerHTML=retry;
    if (!ready) {
      home.hidden=false;
      home.innerHTML=retry;
    }
  }

  function stateText(row) {
    if (!row.enabled) return '已停用';
    if (row.last_discovery?.incomplete) return '部分内容无法读取，已保留原有索引';
    if (active(row)) return row.last_discovery.status==='pending'?'等待扫描':'正在扫描';
    if (problem(row)) return row.last_discovery?.status==='cancelled'?'扫描已取消':
      row.last_discovery?'扫描未完成':'已添加，尚未开始扫描';
    return Number(row.file_count) ? fmtCount(row.file_count)+' 个文件' : '暂无文件';
  }

  function loaded() {
    ready=true;
    renderFirst();
    const items=state.libraries;
    const scanAll=$('#globalScan');
    scanAll.hidden=!isAdmin() || !sources().some(x=>x.enabled);
    scanAll.disabled=sources().every(x=>!x.enabled || active(x));
    $('#libraryCards').innerHTML=items.map(row=>{
      const manage=isAdmin() && !system(row);
      const busy=active(row);
      return `<article class="library-card"><span class="card-leading">${icon('library')}</span>
        <div><h3>${esc(row.name)}</h3><p>${esc(stateText(row))} · ${fmtBytes(row.total_bytes)}
        ${isAdmin() && !system(row) ? ' · '+esc(row.path) : ''}</p>
        ${manage && problem(row) && row.last_discovery?.error ? `<small>${esc(row.last_discovery.error)}</small>`:''}
        </div><div class="card-actions">${action('view-'+row.id,'查看素材','secondary')}
        ${manage && row.enabled && !busy ? action('scan-'+row.id,problem(row)?'重试扫描':'重新扫描','secondary'):''}
        ${manage&&!busy?`<button class="danger" data-delete-library="${row.id}">移除</button>`:''}</div></article>`;
    }).join('') || (isAdmin() ? '<p>添加文件夹后，即可浏览素材。</p>' : '<p>暂无可访问的资料来源，请联系管理员授权。</p>');
    refresh();
    schedule();
  }

  function refresh() {
    status.hidden=true;
    if (!isAdmin() || !ready) { status.replaceChildren(); return; }
    const selected = Number($('#librarySource').value);
    const rows=sources().filter(x=>x.enabled && (!selected || selected===x.id));
    const retry=rows.filter(problem), scanning=rows.filter(active);
    const empty=rows.filter(x=>!problem(x)&&!active(x)&&!Number(x.file_count));
    const hasFiles=rows.some(x=>Number(x.file_count));
    const lines=[];
    for (const row of retry.slice(0,3)) {
      lines.push(`<div><span>${esc(row.name)} · ${esc(stateText(row))}</span>${action('scan-'+row.id,'重试扫描')}</div>`);
    }
    if (retry.length>3) lines.push(action('sources','另有 '+(retry.length-3)+' 个来源需要检查'));
    if (scanning.length) {
      const row=scanning[0];
      lines.push(`<div role="status"><span>${esc(row.name)}${scanning.length>1?' 等 '+scanning.length+' 个来源':''} · ${stateText(row)}
        ${row.last_discovery.progress>0?' '+Math.floor(row.last_discovery.progress*100)+'%':''}，可离开此页</span>${action('tasks','查看进度')}</div>`);
    }
    if (empty.length && !hasFiles) lines.push(`<div><span>${esc(empty[0].name)} · 文件夹已连接，暂未发现文件</span>${action('scan-'+empty[0].id,'重新检查')}</div>`);
    const plan=state.indexStatus?.policy;
    const planned=plan?.enabled && (!plan.library_id || (selected && selected===plan.library_id));
    const compact=hasFiles && !lines.length && !showDiscoveryNote;
    // A healthy source only needs its actions. Keep progress and errors outside the sticky row.
    const toolbar = $('#libraryWorkbench .wb-toolbar');
    if (compact && status.parentElement !== toolbar) toolbar.append(status);
    if (!compact && status.parentElement === toolbar) $('#libraryActiveFilters').after(status);
    status.classList.toggle('compact-source',compact);
    const summary=hasFiles ? (!showDiscoveryNote?'':planned?'已有自动分析计划，可在任务中心调整。':'文件名可搜索，内容分析可稍后设置。') :
      (!rows.length&&!selected?'连接 NAS 上的文件夹，原件保留在原处。':'');
    if (hasFiles || summary || lines.length) {
      lines.push(`<div><span>${esc(summary)}</span><div class="source-actions">${hasFiles?action('ai','设置 AI 分析'):''}${action('add','添加文件夹','secondary')}</div></div>`);
    }
    status.innerHTML=lines.join('');
    status.hidden=!lines.length;
    if (!state.libraryItems.length && lines.length && !hasFiles && !$('#libraryKind').value &&
        !$('#libraryStatus').value && !$('#libraryTag').value && !$('#libraryFavorite').checked && !Object.keys(mediaValues('library')).length) {
      $('#libraryResults').replaceChildren();
    }
  }

  async function recent() {
    if (!state.authReady || state.publicMode || !home.hidden) return;
    const user=state.user, req=++recentRequest;
    const host=$('#dailyFiles');
    try {
      const data=await api('/api/files?limit=4&sort=newest');
      if (user!==state.user || req!==recentRequest) return;
      host.innerHTML=data.items.map(row => {
        const preview = hasVisualThumbnail(row) ? resultThumbnail(row) : '';
        return `<button type="button" class="daily-row" data-source-action="file-${row.id}" title="${esc(row.name)}">
          <span class="daily-thumb">${fileKindIcon(row.kind)}${preview}</span>
          <b>${esc(row.name)}</b><small>${esc(fileKindLabel(row.kind))} · ${fmtBytes(row.size)}</small>
        </button>`;
      }).join('') ||
        (!isAdmin()?'<p>还没有可查看的素材。</p>':sources().some(active)?action('tasks','扫描中，查看进度'):
          sources().length?action('sources','查看资料来源'):action('add','连接 NAS 文件夹'));
      loadResultThumbnails(host);
    } catch(error) {
      if (user===state.user && req===recentRequest) host.textContent='暂时无法读取素材';
    }
  }

  function projects(list,count) {
    $('#dailyProjects').innerHTML = [...list].sort((a,b)=>String(b.updated_at||'').localeCompare(String(a.updated_at||'')))
      .slice(0,3).map(p => {
        const color = /^#[0-9a-f]{6}$/i.test(p.color) ? p.color : 'var(--accent)';
        return `<button type="button" class="daily-row" data-source-action="project-${p.id}" title="${esc(p.name)}">
          <span class="project-glyph" style="--folder:${color}">${icon('library')}</span>
          <b>${esc(p.name)}</b><small>${fmtCount(p.asset_count||0)} 项素材</small>
        </button>`;
      }).join('') || '<p>还没有可查看的项目。</p>';
    $('#dailyReviews').hidden=!count;
    $('#dailyReviews').textContent='待处理审阅 · '+fmtCount(count)+' 条 ›';
  }

  function openAi() {
    const options=sources().filter(x=>x.enabled && x.file_count);
    if (!options.length) return;
    aiForm.reset();
    const select=aiForm.elements.library_id;
    select.replaceChildren(...options.map(x=>new Option(x.name,x.id)));
    if (options.some(x=>x.id===Number($('#librarySource').value))) select.value=$('#librarySource').value;
    aiForm.onchange();
    openModal(ai);
  }
  aiForm.onchange=()=>{
    const night=aiForm.elements.when.value==='night';
    $('#sourceAiHint').textContent=night?'夜间计划全站只有一份。保存前会核对现有设置。':'仅处理所选来源中符合条件的待分析文件。';
    $('button.primary',aiForm).textContent=night?'设置夜间分析':'开始分析';
  };
  aiForm.onsubmit=async event=>{
    event.preventDefault();
    if (!isAdmin()) return;
    const button=$('button.primary',aiForm), select=aiForm.elements.library_id;
    const id=Number(select.value), night=aiForm.elements.when.value==='night';
    if (button.disabled || !id) return;
    const user=state.user;
    button.disabled=true;
    try {
      const scope={library_id:id,kind:'',order:'balanced'};
      if (night) {
        const {policy}=await api('/api/index/status');
        if (user!==state.user || !ai.classList.contains('open')) return;
        if (policy.enabled) {
          $('#sourceAiHint').textContent='已有自动计划，已保留原设置。可在任务中心调整。';
          return;
        }
        if (!await confirmDialog({title:'启用夜间分析？',body:'将为「'+select.selectedOptions[0].textContent+'」启用每晚 00:00 到 07:00 的自动分析，替换原先停用的计划。',confirmText:'启用计划'})) return;
        if (user!==state.user || !ai.classList.contains('open')) return;
        await api('/api/index/policy',{method:'PUT',body:JSON.stringify({...scope,enabled:true,start_hour:0,end_hour:7,batch_size:100})});
        toast('已启用夜间分析');
      } else {
        const result=await api('/api/index',{method:'POST',body:JSON.stringify({...scope,limit:100})});
        toast(result.existing?'已有分析任务在运行':'已提交分析任务，可在任务中心查看');
      }
      closeModal(ai);
      leaveLibrary();
      await loadIndexStatus(true,true);
      refresh();
    } catch(error) { $('#sourceAiHint').textContent=error.message; }
    finally {button.disabled=false;}
  };

  $('#globalScan').onclick=async event=>{
    if (!isAdmin()) return;
    const rows=sources().filter(x=>x.enabled&&!active(x));
    if (!rows.length) return;
    const button=event.currentTarget;
    button.disabled=true;
    try {
      await scan(rows);
    } finally {button.disabled=sources().every(x=>!x.enabled || active(x));}
  };
  document.addEventListener('click',async event=>{
    const btn=event.target.closest('[data-source-action]');
    if (!btn || !state.authReady || state.publicMode) return;
    const [cmd,value]=btn.dataset.sourceAction.split('-'), id=Number(value);
    if (cmd==='favorites' && state.user?.id) return enterLibrary([], false, true);
    if (cmd==='file') return openFileViewer(id);
    if (cmd==='project') return openProject(id);
    if (cmd==='view') return enterLibrary([id]);
    if (!isAdmin()) return;
    if (cmd==='tasks') return showView('tasks');
    if (cmd==='sources') return showView('libraries');
    if (cmd==='ai') return openAi();
    if (cmd==='add') return openPicker();
    if (cmd==='reload') {
      if (await loadLibraries()) {
        if ($('#view-library').classList.contains('active')) await loadLibraryFiles(true);
        else if ($('#view-home').classList.contains('active')) recent();
      }
      return;
    }
    if (cmd==='scan') {
      const row=sources().find(x=>x.id===id);
      if (!row || btn.disabled) return;
      btn.disabled=true;
      try { await scan([row]); } finally {btn.disabled=false;}
    }
  });
  return {openPicker,closePicker,firstRun,authChanged,loaded,unavailable,refresh,recent,projects,leaveLibrary};
}
