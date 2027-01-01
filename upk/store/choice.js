'use strict';
const target = new URL(location.href);
target.searchParams.delete('privacy');
const current = document.querySelector('#current');
document.querySelector('#back').href = target.href;
async function choose(mode) {
  const error = document.querySelector('#choiceError');
  const buttons = [...document.querySelectorAll('button[data-mode]')];
  buttons.forEach(button => { button.disabled = true; });
  try {
    const response = await fetch('/legal/choice', {
      method: mode ? 'POST' : 'GET',
      headers: {'X-Privacy-Choice': '2027-01-01.1', ...(mode ? {'Content-Type':'application/json'} : {})},
      credentials: 'same-origin', cache: 'no-store', body: mode ? JSON.stringify({mode}) : undefined
    });
    if (!response.ok) throw new Error();
    const choice = await response.json();
    if (mode) {
      if (mode === 'withdraw') {
        try {
          localStorage.removeItem('nasAiToken');
        } catch { /* Browser storage may be disabled. The server also closes the session. */ }
      }
      try {
        localStorage.setItem('nasSpacePrivacyRevision', String(Date.now()));
      } catch { /* The server remains authoritative if storage is unavailable. */ }
      // A same-page hash navigation would leave the first-launch document on screen.
      history.replaceState(null, '', target.href);
      location.reload();
    } else if (choice.mode) {
      current.hidden = false;
      current.querySelector('span').textContent = choice.mode === 'local' ? '当前仅使用本地功能' : '当前已启用联网采集';
    }
  } catch {
    error.hidden = false;
    error.textContent = '未能确认隐私选择，请检查连接后重试。';
  } finally {
    buttons.forEach(button => { button.disabled = false; });
  }
}
document.querySelectorAll('button[data-mode]').forEach(button => button.addEventListener('click', () => choose(button.dataset.mode)));
choose();
