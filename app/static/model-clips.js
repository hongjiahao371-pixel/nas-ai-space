import { AnimationMixer, LoopOnce } from './vendor/three/three.module.js';

// Animate only tracks embedded in the model. Keep the initial pose until
// the viewer explicitly plays or scrubs a take.
export function bindModelClips(model, controls, draw) {
  const clips = (model.animations || []).filter(clip =>
    Number.isFinite(clip.duration) && clip.duration > 0 && clip.tracks?.length);
  if (!controls || !clips.length) return () => {};
  const strip = document.createElement('div');
  strip.className = 'model-clips';
  strip.innerHTML = '<select aria-label="动画片段"></select><button type="button" class="secondary" aria-pressed="false">播放动画</button>' +
    '<input type="range" aria-label="动画进度" min="0" step="any" value="0"><span></span><button class="secondary" type="button">初始姿态</button>';
  const [picker,play,position,clock,reset] = strip.children;
  clips.forEach((clip,i) => picker.add(new Option(clip.name || '片段 '+(i+1), String(i))));
  controls.append(strip);
  const mixer = new AnimationMixer(model);
  let frame = 0, last = 0, time = 0, clip, action;
  function update() {
    position.value = String(time);
    clock.textContent = time.toFixed(2)+' / '+clip.duration.toFixed(2)+' 秒';
  }
  function pause() {
    cancelAnimationFrame(frame);
    frame = 0;
    play.textContent = '播放动画';
    play.setAttribute('aria-pressed','false');
  }
  function select() {
    pause();
    mixer.stopAllAction();
    action = null;
    clip = clips[picker.selectedIndex];
    time = 0;
    position.max = String(clip.duration);
    update();
  }
  function seek(value) {
    if (!action) {
      action = mixer.clipAction(clip).setLoop(LoopOnce,1);
      action.clampWhenFinished = true;
      action.play();
    }
    time = Math.min(clip.duration,Math.max(0,value));
    action.paused = false;
    mixer.setTime(time);
    update();
    draw();
  }
  function tick(now) {
    if (!strip.isConnected || document.hidden) return pause();
    seek(time+(now-last)/1000);
    last = now;
    if (time >= clip.duration) pause();
    else frame = requestAnimationFrame(tick);
  }
  picker.onchange = reset.onclick = () => { select(); draw(); };
  position.oninput = () => { pause(); seek(position.valueAsNumber); };
  play.onclick = () => {
    if (frame) return pause();
    if (time >= clip.duration) seek(0);
    play.textContent = '暂停动画';
    play.setAttribute('aria-pressed','true');
    last = performance.now();
    frame = requestAnimationFrame(tick);
  };
  select();
  const visibility = () => { if (document.hidden) pause(); };
  document.addEventListener('visibilitychange',visibility);
  return () => {
    pause();
    document.removeEventListener('visibilitychange',visibility);
    mixer.stopAllAction();
    mixer.uncacheRoot(model);
    strip.remove();
  };
}
