(() => {
  const $ = selector => document.querySelector(selector);
  const report = window.NASAccessAddress.describe(location.origin);
  $('#accessOrigin').textContent = location.origin;
  $('#addressHint').textContent = report.hint;
  async function check() {
    const result = $('#accessResult');
    result.dataset.state = 'checking';result.setAttribute('aria-busy', 'true');
    $('#retryAccess').disabled = true;$('#accessBadge').textContent = '检查中';
    $('#accessStatus').textContent = '正在连接应用…';$('#accessVersion').textContent = '等待响应';
    $('#accessDetail').textContent = '无需登录，不读取项目或素材。';
    const controller = new AbortController();const timer = setTimeout(() => controller.abort(), 12000);
    try {
      const options = {credentials: 'omit', cache: 'no-store', redirect: 'error', signal: controller.signal};
      const response = await fetch('/api/health', options);
      if (!response.ok) throw new Error();
      const health = await response.json();
      if (health.ok !== true || !/^\d+\.\d+\.\d+(?:[-+][\w.-]+)?$/.test(health.version)) throw new Error();
      let brand = 'NAS AI Space';
      try {
        const branding = await fetch('/api/branding', options);
        if (branding.ok) { const data = await branding.json();if (typeof data.name === 'string' && data.name.length <= 100) brand = data.name; }
      } catch { /* A successful health response remains valid if optional branding fails. */ }
      const probe = new URLSearchParams(location.hash.slice(1)).get('probe');
      if (probe && /^[a-f0-9]{48}$/.test(probe)) {
        const receipt = await fetch('/api/public/access-confirm', {...options, method:'POST',
          headers:{'Content-Type':'application/json'}, body:JSON.stringify({payload:probe})});
        if (!receipt.ok) throw new Error();
      }
      $('#accessVersion').textContent = `${brand} · ${health.version}`;
      result.dataset.state = 'ok';$('#accessBadge').textContent = '入口可达';
      $('#accessStatus').textContent = '当前设备可以连接应用';
      $('#accessDetail').textContent = health.bootstrap_required ? '应用尚未完成首次初始化。请管理员先打开工作台完成设置，再创建客户分享。' : '应用已响应。本结果只适用于当前设备和网络，请继续检查实际客户分享。';
    } catch {
      result.dataset.state = 'error';$('#accessBadge').textContent = '未通过';
      $('#accessStatus').textContent = '没有收到应用的有效响应';
      $('#accessVersion').textContent = '未确认';
      $('#accessDetail').textContent = '请检查网络、HTTPS 证书和反向代理。若跳转到其他登录页面，请先完成该入口的访问设置后重试。';
    } finally {
      clearTimeout(timer);result.setAttribute('aria-busy', 'false');$('#retryAccess').disabled = false;
    }
  }
  $('#retryAccess').addEventListener('click', check);
  $('#copyAccess').addEventListener('click', async () => {
    const url = location.origin + '/access-check';
    try { await navigator.clipboard.writeText(url);$('#copyStatus').textContent = '已复制，可在手机移动网络打开检查。'; }
    catch { $('#copyStatus').textContent = '请复制此地址：' + url; }
  });
  check();
})();
