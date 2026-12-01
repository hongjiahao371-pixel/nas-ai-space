/* Shared by customer address controls and the anonymous access check page. */
(() => {
  function describe(value, fallback = location.origin) {
    const entered = String(value || '').trim();
    const raw = entered || fallback;
    let url;
    try {
      if (!/^https?:\/\//i.test(raw) || /[\s\\?#]/.test(raw)) throw new Error();
      url = new URL(raw);
      if (url.username || url.password || url.pathname !== '/' || url.port === '0') throw new Error();
      const host = url.hostname.toLowerCase();
      if (!host || (!host.startsWith('[') && !host.split('.').every(part => /^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$/i.test(part)))) throw new Error();
    } catch {
      return {valid: false, kind: 'invalid', hint: '请填写完整站点地址，例如 https://review.example.com；不带路径、账号、查询参数或分享链接。'};
    }
    const host = url.hostname.toLowerCase();
    const ip = host.split('.').map(Number);
    const ipv4 = ip.length === 4 && ip.every(n => Number.isInteger(n) && n >= 0 && n <= 255);
    const loopback = host === 'localhost' || host.endsWith('.localhost') || host === '[::1]' || (ipv4 && (ip[0] === 127 || ip.every(n => n === 0)));
    const local = loopback || (!host.includes('.') && !host.startsWith('[')) || host.endsWith('.local') || /^\[(?:f[cd][0-9a-f]{2}:|fe[89ab][0-9a-f]:)/i.test(host)
      || (ipv4 && (ip[0] === 10 || (ip[0] === 172 && ip[1] >= 16 && ip[1] <= 31) || (ip[0] === 192 && ip[1] === 168) || (ip[0] === 169 && ip[1] === 254) || (ip[0] === 100 && ip[1] >= 64 && ip[1] <= 127)));
    const kind = loopback ? 'loopback' : local ? 'local' : 'custom';
    let hint = loopback ? '这是本机地址，其他设备打开时会指向它们自己。请改为 NAS 的局域网地址或已配置的外网域名。'
      : local ? '这是局域网或私有网络地址；客户需要在同一网络，或先连接你的 VPN。异地直连请使用已配置的 HTTPS 域名。'
      : url.protocol === 'http:' ? '这是 HTTP 地址。异地分享前请先配置 HTTPS 入口，再用客户所在网络检查。'
      : '地址格式有效，尚未验证能否访问。请打开访问检查页，并核对品牌和版本。';
    if (!entered) hint = '留空时使用当前工作台地址。' + hint;
    return {valid: true, kind, origin: url.origin, checkUrl: url.origin + '/access-check', hint};
  }

  function bind(form) {
    const field = form.elements.share_origin;
    const hint = form.querySelector('[data-access-hint]');
    const link = form.querySelector('[data-access-check]');
    if (!field || !hint || !link) return () => {};
    const update = () => {
      const report = describe(field.value);
      hint.textContent = report.hint;
      hint.dataset.kind = report.kind;
      link.hidden = !report.valid;
      if (report.valid) link.href = report.checkUrl;
      else link.removeAttribute('href');
      field.setCustomValidity(report.valid ? '' : report.hint);
    };
    field.addEventListener('input', update);
    update();
    return update;
  }
  window.NASAccessAddress = {describe, bind};
})();
