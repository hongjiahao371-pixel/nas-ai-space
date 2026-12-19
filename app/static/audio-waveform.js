// A page may contain hundreds of tracks. Decode visible tracks only, two at a time.
const waiting = new Set();
let active = 0;
const visibility = new IntersectionObserver(entries => {
  for (const entry of entries) {
    if (entry.isIntersecting && entry.target.isConnected) waiting.add(entry.target);
    else waiting.delete(entry.target);
  }
  advance();
});
function advance() {
  while (active < 2 && waiting.size) {
    const item = waiting.values().next().value;
    waiting.delete(item);
    visibility.unobserve(item);
    if (!item.isConnected || item.loading) continue;
    active++;
    item.load().finally(() => { active--; advance(); });
  }
}

customElements.define('audio-waveform', class extends HTMLElement {
  connectedCallback() {
    this.textContent = '正在读取波形…';
    visibility.observe(this);
  }
  disconnectedCallback() {
    this.loading?.abort();
    this.loading = null;
    visibility.unobserve(this);
    waiting.delete(this);
  }
  async load() {
    const player = this.parentElement.querySelector('audio');
    if (!player) return;
    const controller = this.loading = new AbortController();
    const {signal} = controller;
    try {
      const src = new URL(player.src);
      if (src.origin !== location.origin || !/^\/api\/(workspace-)?media\/[\w-]+$/.test(src.pathname)) throw Error();
      const response = await fetch(src.pathname + '/waveform', {signal, cache:'no-store'});
      if (!response.ok) throw Error();
      const {peaks} = await response.json();
      if (signal.aborted) return;
      this.innerHTML = '<div><canvas width="1200" height="144" aria-hidden="true"></canvas><input type="range" min="0" step="0.001" value="0" aria-label="波形定位"></div><output></output>';
      const canvas = this.querySelector('canvas'), slider = this.querySelector('input');
      const context = canvas.getContext('2d');
      const label = this.querySelector('output');
      const clock = seconds => Math.floor(seconds / 60) + ':' + String(Math.floor(seconds % 60)).padStart(2,'0');
      const max = Math.max(1, ...peaks);
      const paint = () => {
        const duration = player.duration;
        slider.disabled = !Number.isFinite(duration) || duration <= 0;
        if (slider.disabled) return;
        slider.max = duration;
        slider.value = player.currentTime;
        const played = player.currentTime / duration;
        slider.setAttribute('aria-valuetext', clock(player.currentTime) + ' / ' + clock(duration));
        label.textContent = slider.getAttribute('aria-valuetext');
        context.clearRect(0, 0, canvas.width, canvas.height);
        const step = canvas.width / peaks.length;
        peaks.forEach((level, i) => {
          const h = Math.max(2, level * 134 / max);
          context.fillStyle = i / peaks.length < played ? '#53dfcf' : '#7d96c0';
          context.fillRect(i * step, (144 - h) / 2, step, h);
        });
        context.fillStyle = 'white';
        context.fillRect(played * canvas.width, 0, 3, 144);
      };
      slider.addEventListener('input', () => { player.currentTime = slider.valueAsNumber; paint(); }, {signal});
      for (const event of ['timeupdate','durationchange','loadedmetadata','seeking']) player.addEventListener(event, paint, {signal});
      paint();
    } catch {
      if (signal.aborted) return;
      const retry = document.createElement('button');
      retry.type = 'button';
      retry.className = 'secondary';
      retry.textContent = '重试加载波形';
      this.replaceChildren(retry);
      retry.onclick = () => { this.loading = null; this.connectedCallback(); };
    }
  }
});
