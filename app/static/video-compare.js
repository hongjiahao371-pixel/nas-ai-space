// Synchronize either player's controls. Initially listen to the current version.
export function bindVideoComparison(left, right, status) {
  const players = [left, right];
  const controller = new AbortController();
  let leader = right;
  let frame = 0;
  let disposed = false;
  left.muted = true;
  const end = () => Math.min(...players.map(item => Number.isFinite(item.duration) ? item.duration : Infinity));
  const stop = () => players.forEach(item => item.pause());
  const seek = (source) => {
    const time = Math.max(0, Math.min(source.currentTime, end()));
    players.forEach(item => { if (Math.abs(item.currentTime - time) > .025) item.currentTime = time; });
  };
  const tick = () => {
    if (disposed) return;
    if (!leader.paused && !leader.seeking) {
      const other = players.find(item => item !== leader);
      if (leader.currentTime >= end() - .025) stop();
      else if (other.readyState >= 2 && Math.abs(other.currentTime - leader.currentTime) > .04) seek(leader);
    }
    frame = requestAnimationFrame(tick);
  };
  for (const player of players) {
    const other = players.find(item => item !== player);
    const on = (event, handler) => player.addEventListener(event, handler, {signal:controller.signal});
    on('play', () => {
      if (other.paused) {
        leader = player;
        seek(player);
        other.play().catch(() => {
          if (disposed) return;
          stop(); status.textContent = '播放未开始，请等两侧载入后再点播放';
        });
      }
    });
    on('pause', () => { if (!other.paused) other.pause(); });
    on('seeking', () => seek(player));
    on('ratechange', () => { if (other.playbackRate !== player.playbackRate) other.playbackRate = player.playbackRate; });
    on('ended', stop);
    on('error', () => { stop(); status.textContent = '其中一个版本无法播放，请先生成兼容代理后重试'; });
    on('loadedmetadata', () => {
      if (players.every(item => item.readyState >= 1)) {
        status.textContent = '同步至较短版本结尾';
      }
    });
  }
  frame = requestAnimationFrame(tick);
  return () => { disposed = true; controller.abort(); cancelAnimationFrame(frame); stop(); };
}

// Each share ticket stays tied to the same version, quality and watermark.
// Never substitute the original file or the other side's ticket.
function watchCloudSide(video, peer, label, quality) {
  const url = new URL(video.src);
  if (url.origin !== location.origin || !url.pathname.startsWith('/api/workspace-media/')) return;
  url.searchParams.set('local','true');
  const route = document.createElement('small');
  route.className = 'compare-route';
  route.textContent = quality + ' · 云缓存';
  route.setAttribute('role','status');
  label.append(route);
  const controller = new AbortController();
  let timer;
  const clear = () => { clearTimeout(timer); timer = null; };
  const fallback = event => {
    if (controller.signal.aborted || !video.isConnected) return;
    event?.stopImmediatePropagation();
    clear();
    controller.abort();
    const position = Math.max(video.currentTime,peer.currentTime);
    const playing = !video.paused || !peer.paused;
    const rate = video.playbackRate;
    video.pause();
    peer.pause();
    route.textContent = quality + ' · 已切换 NAS 直连';
    video.onloadedmetadata = () => {
      video.onloadedmetadata = null;
      if (!video.isConnected) return;
      video.playbackRate = rate;
      if (position) video.currentTime = Math.min(position,video.duration);
      if (playing) video.play().catch(()=>{});
    };
    video.src = url.href;
  };
  const watch = () => {
    if (timer || video.ended) return;
    const before = video.currentTime;
    timer = setTimeout(() => {
      timer = null;
      if (video.readyState < 2 || (!video.paused && video.readyState < 3 &&
          Math.abs(before - video.currentTime)<.05)) fallback();
    },10000);
  };
  const on = (name, fn) => video.addEventListener(name,fn,{capture:true,signal:controller.signal});
  on('error',fallback);
  for (const name of ['waiting','stalled','seeking','loadstart']) on(name,watch);
  for (const name of ['playing','canplay','seeked','ended']) on(name,clear);
  watch();
  return () => { clear(); controller.abort(); video.onloadedmetadata = null; };
}

// Pan as a fraction of each image's visible overflow. Letterboxing stays centered.
function bindZoom(stage, sides, select) {
  let x = 0, y = 0, drag;
  const factor = () => Number(select.value);
  const clamp = value => Math.min(1, Math.max(-1, value));
  function bounds(img) {
    const w = img.clientWidth, h = img.clientHeight;
    const scale = factor() * Math.min(w / img.naturalWidth, h / img.naturalHeight);
    return [Math.max(0, img.naturalWidth * scale - w) / 2, Math.max(0, img.naturalHeight * scale - h) / 2];
  }
  function paint() {
    for (const img of stage.querySelectorAll('.compare-plane > img')) {
      if (!img.naturalWidth || !img.naturalHeight) continue;
      const [dx,dy] = bounds(img);
      img.style.transform = factor() === 1 ? '' : 'translate('+x*dx+'px,'+y*dy+'px) scale('+factor()+')';
    }
  }
  select.onchange = () => {
    if (factor() === 1) x = y = 0;
    stage.classList.toggle('zoomed',factor() > 1);
    stage.tabIndex = factor() > 1 ? 0 : -1;
    paint();
  };
  stage.addEventListener('load',paint,true);
  const resize = new ResizeObserver(paint);
  sides.forEach(side => resize.observe(side));
  stage.onpointerdown = e => {
    if (!e.target.matches('.compare-plane > img') || factor() === 1 || e.button || !e.isPrimary) return;
    e.preventDefault();
    const [dx,dy] = bounds(e.target);
    drag = {id:e.pointerId, startX:e.clientX, startY:e.clientY, x,y,dx,dy};
    stage.setPointerCapture(e.pointerId);
  };
  stage.onpointermove = e => {
    if (drag?.id !== e.pointerId) return;
    if (drag.dx) x = clamp(drag.x + (e.clientX - drag.startX)/drag.dx);
    if (drag.dy) y = clamp(drag.y + (e.clientY - drag.startY)/drag.dy);
    paint();
  };
  stage.onlostpointercapture = () => { drag = null; };
  stage.onkeydown = e => {
    if (e.target !== stage || !e.key.startsWith('Arrow')) return;
    e.preventDefault();
    e.stopPropagation();
    x = clamp(x + (e.key === 'ArrowLeft' ? .2 : e.key === 'ArrowRight' ? -.2 : 0));
    y = clamp(y + (e.key === 'ArrowUp' ? .2 : e.key === 'ArrowDown' ? -.2 : 0));
    paint();
  };
  return () => { resize.disconnect(); stage.removeEventListener('load',paint,true); };
}

// The guest caller supplies only tickets already present in the authorized share.
export function mountComparison(host, versions, left, right, {change, audio, watermark = '', pageImage, onTime}) {
  const kind = right.kind;
  const timed = kind === 'video' || kind === 'audio';
  const pages = kind === 'pages';
  const visual = pages || kind === 'image' || kind === 'video';
  const pickers = document.createElement('div');
  pickers.className = 'compare-pickers';
  const picks = ['左侧版本','右侧版本'].map((name, i) => {
    const label = document.createElement('label');
    label.textContent = name;
    const select = document.createElement('select');
    select.setAttribute(i ? 'data-compare-right' : 'data-compare-left', '');
    for (const item of versions) select.add(new Option('V'+item.version_number+' · '+(item.label || item.file_name), item.id));
    select.value = String(i ? right.id : left.id);
    select.onchange = () => {
      const [a,b] = picks.map(el => Number(el.value));
      if (a === b) change(right.id, left.id);
      else change(a,b);
    };
    label.append(select);
    pickers.append(label);
    return select;
  });
  const tools = document.createElement('div');
  tools.className = 'compare-tools';
  tools.innerHTML = (visual ? '<select aria-label="对比方式"><option value="split">并排</option><option value="wipe">滑动对比</option><option value="diff">差异高亮</option></select>' : '') +
    (timed ? '<button type="button" data-sync-play>播放</button><button type="button" data-switch-audio>声音 · 右侧</button><input type="range" aria-label="同步定位" min="0" value="0" step="0.001" disabled>' : '') +
    (pages || kind === 'image' ? '<select aria-label="同步缩放"><option value="1">适应窗口</option><option value="2">放大 2×</option><option value="4">放大 4×</option><option value="8">放大 8×</option></select>' : '') +
    (pages ? '<span class="compare-pages"><button type="button" data-prev>上一页</button><input type="number" aria-label="对比页码" min="1" step="1"><button type="button" data-next>下一页</button></span>' : '') +
    '<span role="status" class="compare-sync-status"></span>';
  const status = tools.querySelector('[role=status]');
  const stage = document.createElement('div');
  stage.className = 'version-compare';
  const sides = [left,right].map((item,i) => {
    const side = document.createElement('div');
    side.className = i ? 'compare-plane' : 'compare-plane compare-overlay';
    if (kind === 'audio') side.innerHTML = audio(item.url);
    else if (!pages) {
      const media = document.createElement(kind === 'video' ? 'video' : 'img');
      if (kind === 'video') {
        media.playsInline = media.controls = true;
        media.preload = 'auto';
        media.dataset.frameRate = Number(item.frame_rate) || 25;
      }
      if (kind === 'image') {
        media.alt = i ? '右侧版本' : '左侧版本';
        media.onerror = () => { status.textContent = '图片已失效，请刷新后重试'; };
      }
      media.src = item.url;
      side.append(media);
    }
    stage.append(side);
    return side;
  });
  const slider = document.createElement('input');
  slider.type = 'range';
  slider.className = 'compare-slider';
  slider.setAttribute('aria-label','版本对比范围');
  slider.value = 50;
  stage.append(slider);
  const mark = document.createElement('div');
  mark.className = 'compare-mark';
  if (watermark) mark.innerHTML = watermark;
  stage.append(mark);
  const choose = tools.querySelector('select');
  const compact = window.matchMedia('(max-width:720px)');
  function describeSides() {
    const stacked = compact.matches && stage.dataset.layout === 'split';
    picks[0].parentNode.firstChild.data = stacked ? '上方版本' : '左侧版本';
    picks[1].parentNode.firstChild.data = stacked ? '下方版本' : '右侧版本';
    const sound = tools.querySelector('[data-switch-audio]');
    if (sound) sound.textContent = '声音 · ' + (sound.dataset.first === 'true' ? (stacked ? '上方' : '左侧') : (stacked ? '下方' : '右侧'));
  }
  compact.addEventListener('change',describeSides);
  function mode() {
    stage.dataset.layout = choose?.value || 'split';
    describeSides();
    slider.hidden = stage.dataset.layout !== 'wipe';
    sides[0].style.clipPath = slider.hidden ? '' : 'inset(0 ' + (100 - slider.value) + '% 0 0)';
    if (stage.dataset.layout === 'split') {
      for (const side of sides) if (watermark) side.insertAdjacentHTML('beforeend', watermark);
      mark.hidden = true;
    } else {
      mark.hidden = false;
    }
    for (const video of stage.querySelectorAll('video')) video.controls = stage.dataset.layout === 'split';
  }
  if (choose) {
    choose.value = kind === 'image' ? 'wipe' : 'split';
    choose.onchange = () => {
      stage.querySelectorAll('.compare-plane > .review-watermark,.compare-plane > .public-overlay').forEach(node=>node.remove());
      mode();
    };
  }
  slider.oninput = mode;
  mode();
  host.replaceChildren(pickers, stage, tools);
  const zoom = tools.querySelector('[aria-label="同步缩放"]');
  const stopZoom = zoom && bindZoom(stage,sides,zoom);
  let stop, serial = 0;
  const routes = [];
  const temporary = new Set();
  function release() {
    temporary.forEach(url => URL.revokeObjectURL(url));
    temporary.clear();
  }
  if (pages) {
    const input = tools.querySelector('input'), prev = tools.querySelector('[data-prev]'), next = tools.querySelector('[data-next]');
    const count = Math.max(left.available,right.available);
    input.max = count;
    async function go(n) {
      n = Math.min(count, Math.max(1, Math.floor(n) || 1));
      const request = ++serial;
      input.value = n;
      prev.disabled = n <= 1;
      next.disabled = n >= count;
      status.textContent = '第 '+n+' / '+count+' 页';
      release();
      await Promise.all([left,right].map(async (v,i) => {
        const side = sides[i];
        side.textContent = n > v.available ? '此版本没有对应预览页' : '正在读取…';
        if (n <= v.available) {
          try {
            const url = await pageImage(v,n);
            if (serial !== request) { if (url.startsWith('blob:')) URL.revokeObjectURL(url); return; }
            if (url.startsWith('blob:')) temporary.add(url);
            const image = new Image();
            image.alt = 'V'+v.version_number+' · 第 '+n+' 页';
            image.onerror = () => { if (request === serial) side.textContent = '该页不可用，请刷新'; };
            image.src = url;
            side.replaceChildren(image);
          } catch { if (request === serial) side.textContent = '页面读取失败'; }
        }
        if (request === serial && watermark && stage.dataset.layout === 'split' && !side.querySelector('.public-overlay,.review-watermark')) side.insertAdjacentHTML('beforeend',watermark);
      }));
    }
    prev.onclick = () => go(input.valueAsNumber - 1);
    next.onclick = () => go(input.valueAsNumber + 1);
    input.onchange = () => go(input.valueAsNumber);
    go(1);
  }
  if (timed) {
    const [a,b] = stage.querySelectorAll('video,audio');
    if (left.cloud) routes.push(watchCloudSide(a,b,picks[0].parentNode,left.cloud));
    if (right.cloud) routes.push(watchCloudSide(b,a,picks[1].parentNode,right.cloud));
    stop = bindVideoComparison(a,b,status);
    const play = tools.querySelector('[data-sync-play]'), sound = tools.querySelector('[data-switch-audio]'), range = tools.querySelector('input');
    let speaker = b;
    play.onclick = () => {
      if (b.paused) b.play().catch(() => { status.textContent = '请等待两个版本载入后再试'; });
      else b.pause();
    };
    sound.onclick = () => {
      speaker = speaker === a ? b : a;
      a.muted = speaker !== a;
      b.muted = speaker !== b;
      sound.dataset.first = String(speaker === a);
      describeSides();
    };
    const update = () => {
      const end = Math.min(a.duration,b.duration);
      if (Number.isFinite(end) && end > 0) {
        range.disabled = false;
        range.max = end;
        range.value = b.currentTime;
      }
      play.textContent = b.paused ? '播放' : '暂停';
      onTime?.();
    };
    range.oninput = () => { a.currentTime = b.currentTime = range.valueAsNumber; };
    for (const media of [a,b]) {
      for (const event of ['loadedmetadata','timeupdate','play','pause']) media.addEventListener(event,update);
      media.addEventListener('volumechange', () => {
        if (media.muted || speaker === media) return;
        speaker.muted = true;
        speaker = media;
        sound.dataset.first = String(speaker === a);
        describeSides();
      });
    }
    update();
  }
  return () => {
    compact.removeEventListener('change',describeSides);
    ++serial;
    release();
    routes.forEach(cleanup => cleanup?.());
    stopZoom?.();
    stop?.();
    for (const media of stage.querySelectorAll('video,audio')) {
      media.removeAttribute('src');
      media.load();
    }
  };
}
