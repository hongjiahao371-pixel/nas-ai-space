// Synchronize either player's controls. Only the right (current) version has audio.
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
        status.textContent = '同步播放与定位 · 声音来自右侧 · 播放至较短版本结尾';
      }
    });
  }
  frame = requestAnimationFrame(tick);
  return () => { disposed = true; controller.abort(); cancelAnimationFrame(frame); stop(); };
}
