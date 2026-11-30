// Member links contain identifiers only. Access is checked by the normal APIs.
const ids = ['project', 'folder', 'asset', 'version', 'comment', 'file'];

export function parseWorkspaceLink(hash) {
  const [view, query = ''] = String(hash).replace(/^#/, '').split('?');
  const params = new URLSearchParams(query);
  const target = {view};
  for (const key of ids) {
    if (!params.has(key)) continue;
    const value = params.get(key);
    if (!/^[1-9]\d*$/.test(value) || !Number.isSafeInteger(Number(value))) throw new Error('链接中的位置无效');
    target[key] = Number(value);
  }
  if (params.has('time')) {
    const value = params.get('time');
    if (!/^\d+(\.\d+)?$/.test(value) || Number(value) > 604800) throw new Error('链接中的时间点无效');
    target.time = Number(value);
  }
  if ((target.folder || target.asset) && !target.project ||
      (target.version || target.comment) && !target.asset ||
      target.project && view !== 'project' || target.file && view !== 'library' ||
      target.file && target.project) throw new Error('链接中的位置不完整');
  return target;
}

export function makeWorkspaceLink(base, target) {
  const params = new URLSearchParams();
  for (const key of [...ids, 'time']) {
    if (target[key] != null) params.set(key, String(target[key]));
  }
  const view = target.file ? 'library' : 'project';
  const hash = `${view}?${params}`;
  parseWorkspaceLink(hash);
  const url = new URL(base);
  // Never propagate session tokens, customer share tokens, or other URL data.
  return `${url.origin}${url.pathname}#${hash}`;
}
