(() => {
  if (globalThis.__nasClipperTools) return;
  globalThis.__nasClipperTools = true;
  const extension = globalThis.browser ?? globalThis.chrome;
  let current;

  function dismiss() {
    current?.controller.abort();
    current?.host.remove();
    current = null;
  }

  function panel() {
    dismiss();
    const host = document.createElement('div');
    host.dataset.nasCaptureOverlay = '';
    host.style.cssText = 'all:initial;position:fixed;inset:0;z-index:2147483647;pointer-events:none;';
    const shadow = host.attachShadow({mode:'closed'});
    shadow.innerHTML = `<style>
      *{box-sizing:border-box;font:14px system-ui,sans-serif} button{font:inherit;color:inherit;cursor:pointer}
      aside{position:fixed;color:white;background:#10213d;border:1px solid #5f85c6;border-radius:10px;padding:10px 12px}
      .hint{top:14px;left:50%;transform:translateX(-50%);max-width:92vw;pointer-events:auto;white-space:nowrap}
      button{margin-left:10px;background:none;border:0;text-decoration:underline}
      .layer{position:fixed;inset:0;cursor:crosshair;touch-action:none;pointer-events:auto}
      .selection{position:fixed;outline:2px solid #7eb0ff;background:#377de826;pointer-events:none}
      .drop{bottom:24px;right:24px;width:215px;text-align:center;border-style:dashed;pointer-events:auto}
      .drop[data-over]{background:#1b4c85}
    </style>`;
    document.documentElement.append(host);
    const controller = new AbortController();
    current = {host, shadow, controller};
    document.addEventListener('keydown', event => {
      if (event.key === 'Escape') dismiss();
    }, {capture:true, signal:controller.signal});
    return current;
  }

  function notice(message) {
    const {shadow} = panel();
    const hint = document.createElement('aside');
    hint.className = 'hint';
    hint.textContent = message;
    shadow.append(hint);
    const active = current;
    setTimeout(() => { if (current === active) dismiss(); }, 2800);
  }

  async function save(payload) {
    try {
      const response = await extension.runtime.sendMessage(payload);
      notice(response?.message || '采集失败，请重试');
    } catch (error) { notice(error.message || '采集失败'); }
  }

  function region() {
    const {shadow, controller} = panel();
    shadow.innerHTML += '<div class="layer"></div><div class="selection" hidden></div><aside class="hint">拖动框选截图范围<button type="button">取消</button></aside>';
    shadow.querySelector('button').onclick = dismiss;
    const layer = shadow.querySelector('.layer');
    const selection = shadow.querySelector('.selection');
    const options = {signal:controller.signal};
    let first;
    const box = event => {
      const x = Math.min(innerWidth, Math.max(0, event.clientX));
      const y = Math.min(innerHeight, Math.max(0, event.clientY));
      return [Math.min(first.x,x), Math.min(first.y,y), Math.max(first.x,x), Math.max(first.y,y)];
    };
    layer.addEventListener('pointerdown', event => {
      if (event.button !== 0) return;
      first = {x:event.clientX,y:event.clientY};
      selection.hidden = false;
      layer.setPointerCapture(event.pointerId);
    }, options);
    layer.addEventListener('pointermove', event => {
      if (!first) return;
      const [left,top,right,bottom] = box(event);
      Object.assign(selection.style,{left:left+'px',top:top+'px',width:(right-left)+'px',height:(bottom-top)+'px'});
    }, options);
    layer.addEventListener('pointercancel', dismiss, options);
    layer.addEventListener('pointerup', event => {
      if (!first) return;
      const [left,top,right,bottom] = box(event);
      if (right-left<8 || bottom-top<8) { selection.hidden=true; first=null; return; }
      dismiss();
      // Two paint frames give the browser time to remove the selection outline before the screenshot.
      requestAnimationFrame(() => requestAnimationFrame(() => save({action:'nas-save-region',
        rect:[left/innerWidth,top/innerHeight,right/innerWidth,bottom/innerHeight]})));
    }, options);
  }

  function drag() {
    const {shadow,controller} = panel();
    shadow.innerHTML += '<aside class="drop">把网页图片拖到这里<button type="button">关闭</button></aside>';
    shadow.querySelector('button').onclick = dismiss;
    const drop = shadow.querySelector('.drop');
    const options = {signal:controller.signal};
    let image;
    document.addEventListener('dragstart', event => {
      const target = event.target.closest?.('img');
      image = event.isTrusted && target ? {source:target.currentSrc || target.src, title:target.alt.trim().slice(0,90)} : null;
    }, {capture:true, ...options});
    document.addEventListener('dragend', () => { image=null; }, {capture:true,...options});
    drop.addEventListener('dragover', event => {
      if (!image) return;
      event.preventDefault();
      drop.setAttribute('data-over','');
      event.dataTransfer.dropEffect = 'copy';
    },options);
    drop.addEventListener('dragleave', () => drop.removeAttribute('data-over'),options);
    drop.addEventListener('drop', event => {
      if (!image || !event.isTrusted) return;
      event.preventDefault();
      const payload = image;
      dismiss();
      save({action:'nas-save-drop', ...payload});
    },options);
  }

  extension.runtime.onMessage.addListener((message,sender,reply) => {
    if (message?.action !== 'nas-capture-tool') return;
    if (message.tool === 'region') region();
    if (message.tool === 'drag') drag();
    reply({ok:true});
  });
})();
