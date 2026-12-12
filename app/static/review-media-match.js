// Only relative names and byte counts leave the browser's file picker, never file contents.
const fold = text => text.normalize('NFC').toLowerCase();
const leaf = path => path.split('/').at(-1);
const keyOf = item => fold(item.name);

export function relativePath(text, windows) {
  const parts = text.replaceAll('\\', '/').split('/');
  for (const part of parts) {
    if (!part || part === '.' || part === '..' || /[:\x00-\x1f]/.test(part)) return '';
    if (windows && (/[<>"|?*]|[. ]$/.test(part) || /^(con|prn|aux|nul|com[1-9]|lpt[1-9])(\.|$)/i.test(part))) return '';
  }
  return parts.join('/');
}

export function folderIndex(files, windows) {
  const byName = new Map(), byPath = new Map();
  let root;
  for (const file of files) {
    const [parent, ...parts] = file.webkitRelativePath.split('/');
    if (!root) root = parent;
    if (!parent || root !== parent || !parts.length) throw new Error('请一次选择一个完整目录。');
    const path = parts.join('/');
    if (path !== relativePath(path, windows)) continue;
    byPath.set(path, file.size);
    const key = fold(leaf(path));
    if (!byName.has(key)) byName.set(key, []);
    byName.get(key).push(path);
  }
  if (!byPath.size) throw new Error('目录中没有可匹配的文件。');
  return {root, byName, byPath};
}

function sizeFits(row, index, path) {
  return !row.size || row.size === index.byPath.get(path);
}

export function suggestPaths(rows, index) {
  const first = new Map(), ambiguous = new Set();
  const suggestions = rows.map(row => {
    const paths = index ? index.byName.get(keyOf(row)) || [] : [row.name];
    const options = index ? paths.filter(path => sizeFits(row, index, path)) : paths;
    const path = options.length === 1 ? options[0] : '';
    const key = fold(path);
    if (first.has(key) && first.get(key) !== row.source) ambiguous.add(key);
    first.set(key, row.source);
    const hint = !paths.length ? '未找到同名文件' : !options.length ? '文件大小不符' :
      options.length > 1 ? '有多个同名候选，请选择' : '';
    return {...row, path, options, hint};
  });
  for (const row of suggestions) {
    if (row.path && ambiguous.has(fold(row.path))) {
      row.hint = '不同原片同名，请分别指定路径';
      row.path = '';
    }
  }
  return suggestions;
}

export function checkPaths(rows, index, windows) {
  const used = new Map();
  const issues = new Map();
  for (const row of rows) {
    const path = relativePath(row.path, windows);
    if (!row.path) issues.set(row, row.hint || '请填写相对路径');
    else if (!path) issues.set(row, '请填写目录内的相对路径，不能包含上级目录或盘符');
    else if (index && !index.byPath.has(path)) issues.set(row, '所选目录中没有这个文件');
    else if (index && !sizeFits(row, index, path)) issues.set(row, '文件大小不符，请核对版本');
    else {
      const key = fold(path);
      let ref = used.get(key);
      if (!ref) {
        ref = {source: row.source, rows: []};
        used.set(key, ref);
      }
      ref.rows.push(row);
      if (ref.source !== row.source) ref.conflict = true;
    }
  }
  for (const ref of used.values()) {
    if (ref.conflict) ref.rows.forEach(row => issues.set(row, '不同原片不能指向同一路径'));
  }
  return issues;
}
