// The extension stores pending requests separately from compact, credential-free receipts.
globalThis.NASUploadQueue = (() => {
  const {extension, webUrl, sourcePage, readMedia, uploadReceipt} = NASClipper;
  const channel = new BroadcastChannel('nas-upload-records');
  const active = ['queued', 'reading', 'sending'];
  let opening;

  function openDatabase() {
    if (!opening) opening = new Promise((resolve, reject) => {
      const request = indexedDB.open('nas-capture-uploads', 1);
      request.onupgradeneeded = () => {
        const db = request.result;
        const records = db.createObjectStore('records', {keyPath:'id', autoIncrement:true});
        records.createIndex('status', 'status');
        db.createObjectStore('payloads');
      };
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => {opening = null; reject(request.error);};
    });
    return opening;
  }

  async function transaction(mode, run) {
    const db = await openDatabase();
    return new Promise((resolve, reject) => {
      const tx = db.transaction(['records', 'payloads'], mode);
      let result;
      tx.oncomplete = () => {
        if (mode === 'readwrite') channel.postMessage('changed');
        resolve(result);
      };
      tx.onabort = () => reject(tx.error || new Error('上传队列写入失败'));
      try {
        run(tx.objectStore('records'), tx.objectStore('payloads'), value => {result = value;});
      } catch (error) { tx.abort(); reject(error); }
    });
  }

  async function digestValue(value) {
    const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(value));
    return Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2,'0')).join('');
  }

  async function enqueue(connection, options, items) {
    if (!connection?.token) throw new Error('请先连接 NAS 项目');
    const key = await digestValue(connection.token);
    const batch = crypto.randomUUID();
    // Compare exact media URLs locally without retaining signed links in upload history.
    const sources = await Promise.all(items.map(item => item.url ? digestValue(item.url) : null));
    const endpoint = webUrl(connection.endpoint).origin;
    if ((options.endpoint && options.endpoint !== endpoint) ||
        (connection.projectId && options.projectId && options.projectId !== connection.projectId)) {
      throw new Error('采集目标已更换，请重新选择文件夹。');
    }
    const route = {endpoint, projectId:connection.projectId || options.projectId || null, project:connection.projectName || options.projectName || '',
      folderId:options.folderId || null, folder:options.folderName || ''};
    return transaction('readwrite', (records, payloads, done) => {
      const ids = [];
      for (const [index,item] of items.entries()) {
        const entry = {title:String(item.title || '网页素材').slice(0,110), kind:item.kind,
          ...route, batch, sourceKey:sources[index], status:'queued', created:Date.now()};
        const request = records.add(entry);
        request.onsuccess = () => {
          ids.push(request.result);
          payloads.add({key, media:item.media, url:item.url, page:sourcePage(item.page),
            author:item.author || '', prompt:item.prompt || '', tags:item.tags ?? options.tags ?? []}, request.result);
        };
      }
      done(ids);
    });
  }

  function next(status) {
    return transaction('readonly', (records, payloads, done) => {
      const request = records.index('status').get(status);
      request.onsuccess = () => done(request.result);
    });
  }

  function change(id, expected, status, fields = {}, nonce) {
    return transaction('readwrite', (records, payloads, done) => {
      const request = records.get(id);
      request.onsuccess = () => {
        const row = request.result;
        if (!row || !expected.includes(row.status) || (nonce && row.repair?.nonce !== nonce)) return done(false);
        records.put({...row, ...fields, status, updated:Date.now()});
        if (!active.includes(status)) payloads.delete(id);
        done(true);
      };
    });
  }

  function getPayload(id) {
    return transaction('readonly', (_, payloads, done) => {
      const request = payloads.get(id);
      request.onsuccess = () => done(request.result);
    });
  }

  async function originalProject(row, key) {
    const saved = await extension.storage.local.get(['connection', 'otherConnections']);
    for (const project of [saved.connection, ...(saved.otherConnections || [])]) {
      if (project?.endpoint !== row.endpoint || (row.projectId && project.projectId && row.projectId !== project.projectId)) continue;
      if (await digestValue(project.token) === key) return project;
    }
  }

  // Only known failures can accept a user-selected replacement. Never store a rejected
  // file, the media URL (often signed), or the connection token in the failed receipt.
  function repairableFailure(row, payload, stage, message) {
    if (!row.projectId || !row.batch || !['image','svg','video'].includes(row.kind))
      return change(row.id, [stage], 'failed', {message});
    const {key, page, author, prompt, tags} = payload;
    let filename = payload.filename || row.title;
    if (payload.url) {
      try {
        const path = decodeURIComponent(webUrl(payload.url).pathname.split('/').pop());
        if (/^[^/?#\\]{1,160}\.(?:jpe?g|webp|png|gif|svg|mp4)$/i.test(path)) filename = path;
      } catch { /* Display the original title if the URL had no usable filename. */ }
    }
    return change(row.id, [stage], 'failed', {message,
      repair:{key, page, author, prompt, tags, filename, nonce:crypto.randomUUID()}});
  }

  // Check every failed receipt before writing anything. Two tabs picking files for the
  // same batch cannot upload the same failure twice, even if a replacement also fails.
  async function replaceFiles(items) {
    if (!items.length || items.length > 20 || new Set(items.map(item=>item.row.id)).size !== items.length)
      throw new Error('请选择 1 到 20 个不同的失败项。');
    const target = items[0].row;
    const updated = await transaction('readwrite', (records, payloads, done) => {
      const pending = [];
      for (const {row, file} of items) {
        const request = records.get(row.id);
        request.onsuccess = () => {
          const task = request.result;
          if (!task?.repair || task.status !== 'failed' || task.repair.nonce !== row.repair.nonce ||
              task.batch !== target.batch || task.endpoint !== target.endpoint || task.projectId !== target.projectId ||
              task.folderId !== target.folderId || task.repair.key !== target.repair.key) return;
          pending.push({task, file});
          if (pending.length !== items.length) return;
          for (const {task, file} of pending) {
            const {key, page, author, prompt, tags, filename} = task.repair;
            delete task.repair;
            delete task.message;
            records.put({...task, status:'queued', updated:Date.now()});
            payloads.put({key, page, author, prompt, tags, filename, media:file.slice(0,file.size,file.type)}, task.id);
          }
          done(true);
        };
      }
    });
    if (!updated) throw new Error('记录已更新，请关闭并重新查看上传队列。');
  }

  async function processItem(row) {
    if (row.status === 'queued' && !await change(row.id, ['queued'], 'reading')) return;
    const payload = await getPayload(row.id);
    if (!payload) {
      await change(row.id, ['reading'], 'failed', {message:'排队素材已失效，请重新采集。'});
      return;
    }
    let media;
    let connection;
    try {
      connection = await originalProject(row,payload.key);
      if (!connection) {
        await change(row.id, ['reading'], 'failed', {message:'目标连接已更换，请在原项目中重新采集。'});
        return;
      }
      media = payload.media;
      if (payload.url) {
        const response = await fetch(webUrl(payload.url), {credentials:'omit',redirect:'error',signal:AbortSignal.timeout(30000)});
        if ([401,403].includes(response.status)) {
          await repairableFailure(row, payload, 'reading', '来源网站拒绝扩展读取（'+response.status+'）。可用已获授权的本机原件补传。');
          return;
        }
        media = await readMedia(response, row.kind);
        if (!await originalProject(row,payload.key)) {
          await change(row.id, ['reading'], 'failed', {message:'原项目连接已移除或更换，请重新采集。'});
          return;
        }
      }
    } catch {
      await repairableFailure(row, payload, 'reading', '未能读取素材，请检查来源是否仍可访问。');
      return;
    }
    if (!await change(row.id, ['reading'], 'sending')) return;
    try {
      const result = await uploadReceipt(connection, media, row.title, payload.page, payload.prompt,
        row.kind === 'svg' ? 'image' : row.kind, payload.author, {folderId:row.folderId, tags:payload.tags});
      if (row.projectId && result.project_id !== row.projectId)
        throw new Error('NAS 回执中的项目与采集目标不符');
      await change(row.id, ['sending'], 'saved', {
        projectId:result.project_id, assetId:result.asset_id, title:result.title || row.title,
      });
    } catch (error) {
      if ([400,413,415,422].includes(error.status)) {
        await repairableFailure(row, payload, 'sending', 'NAS 拒绝上传（'+error.status+'），请核对文件大小和格式。');
        return;
      }
      const rejected = error.status >= 400 && error.status < 500 && ![408,499].includes(error.status);
      await change(row.id, ['sending'], rejected ? 'failed' : 'unknown', {
        message:rejected ? 'NAS 拒绝上传（' + error.status + '），请检查项目权限或文件格式。' : '没有收到入库确认，请先到目标文件夹核对。',
      });
    }
  }

  function list() {
    return transaction('readonly', (records, _, done) => {
      const request = records.getAll();
      request.onsuccess = () => done(request.result.reverse());
    });
  }

  function trimHistory() {
    return transaction('readwrite', (records) => {
      let count = 0;
      const request = records.openCursor(null, 'prev');
      request.onsuccess = () => {
        const cursor = request.result;
        if (!cursor) return;
        if (!active.includes(cursor.value.status) && ++count > 100) cursor.delete();
        cursor.continue();
      };
    });
  }

  // Only the worker drains. A lost response is never replayed as another project asset.
  async function drain() {
    return navigator.locks.request('nas-capture-upload-worker', async () => {
      let row;
      while ((row = await next('sending'))) {
        await change(row.id, ['sending'], 'unknown', {message:'发送时浏览器中断，请先到目标文件夹核对。'});
      }
      while ((row = await next('reading')) || (row = await next('queued'))) await processItem(row);
      await trimHistory();
    });
  }

  async function kick() {
    const result = await extension.runtime.sendMessage({action:'nas-process-uploads'});
    if (!result?.ok) throw new Error('上传工作进程尚未完成，请查看上传队列。');
  }

  async function saveOne(connection, options, media, title, page, prompt, kind, author) {
    const [id] = await enqueue(connection, options, [{media,title,page,prompt,kind,author}]);
    if (globalThis.NASUploadWorker) await drain(); else await kick();
    const row = await transaction('readonly', (records, _, done) => {
      const request = records.get(id); request.onsuccess = () => done(request.result);
    });
    if (row?.status !== 'saved') throw new Error(row?.message || '请在上传队列查看结果。');
    return row.title;
  }

  return {enqueue, list, drain, kick, saveOne, sourceKey:digestValue, replaceFiles,
    repairTarget:row => originalProject(row,row.repair.key),
    discard:row => change(row.id, ['failed'], 'cancelled', {repair:null, message:'已清除补传信息。'}, row.repair.nonce),
    cancel:id => change(id, ['queued','reading'], 'cancelled')};
})();
