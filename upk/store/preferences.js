// Consent is browser-specific. No optional capture controls until the server confirms the grant.
'use strict';
window.addEventListener('storage', event => {
  if (event.key === 'nasSpacePrivacyRevision') location.reload();
});
window.addEventListener('pageshow', event => {
  if (event.persisted) location.reload();
});
fetch('/legal/choice', {cache: 'no-store', credentials: 'same-origin'})
  .then(reply => reply.ok ? reply.json() : null)
  .then(state => {
    if (state?.mode === 'capture') document.documentElement.classList.add('allow-capture');
  })
  .catch(() => {});
