import {checkPaths, folderIndex, relativePath, suggestPaths} from './review-media-match.js?v=135';

export function showMediaPlan(panel, plan) {
  const {manifest, windows} = plan;
  const list = panel.querySelector('.relink-list');
  const picker = panel.querySelector('input[type=file]');
  const count = panel.querySelector('[data-relink-count]');
  const status = panel.querySelector('[data-relink-status]');
  const prev = panel.querySelector('[data-prev]');
  const next = panel.querySelector('[data-next]');
  const reset = panel.querySelector('[data-relink-reset]');
  const pageSize = 16;
  let index = null, start = 0, revision = 0;
  let rows = suggestPaths(manifest, null);
  const visible = new Map();

  function validate() {
    const issues = checkPaths(rows, index, windows);
    for (const [row, {input, note}] of visible) {
      const problem = issues.get(row);
      input.setAttribute('aria-invalid', String(!!problem));
      note.textContent = problem || (!index ? '待人工核对' : row.size ? '路径和大小一致' : '仅核对路径');
      note.classList.toggle('relink-warning', !!problem);
    }
    count.textContent = rows.length + ' 条时间线含视频 · ' + (issues.size ? issues.size + ' 条待处理' : '路径已填写');
    return issues;
  }

  function render() {
    visible.clear();
    list.replaceChildren();
    for (const row of rows.slice(start, start + pageSize)) {
      const item = document.createElement('div');
      const title = document.createElement('strong');
      title.textContent = row.title + ' · V' + row.version;
      const source = document.createElement('small');
      source.textContent = row.name + (row.size ? ' · ' + row.size.toLocaleString() + ' 字节' : '');
      const input = document.createElement('input');
      input.type = 'text';
      input.autocomplete = 'off';
      input.spellcheck = false;
      input.placeholder = '相对路径，如 机位A/片头.mov';
      input.setAttribute('aria-label', title.textContent + ' 的相对路径');
      input.value = row.path;
      input.oninput = () => {
        revision++;
        row.path = input.value;
        validate();
      };
      const note = document.createElement('small');
      item.append(title, source);
      if (index && row.options.length > 1) {
        const select = document.createElement('select');
        select.setAttribute('aria-label', title.textContent + ' 的同名文件');
        select.add(new Option('选择子目录中的同名文件', ''));
        row.options.forEach(path => select.add(new Option(path, path)));
        select.value = row.path;
        select.onchange = () => {
          revision++;
          row.path = input.value = select.value;
          validate();
        };
        input.addEventListener('input', () => { select.value = input.value; });
        item.append(select);
      }
      item.append(input, note);
      list.append(item);
      visible.set(row, {input, note});
    }
    prev.disabled = start === 0;
    next.disabled = start + pageSize >= rows.length;
    panel.querySelector('.relink-pages').hidden = rows.length <= pageSize;
    panel.querySelector('[data-range]').textContent = (start + 1) + '–' + (start + visible.size) + ' / ' + rows.length;
    reset.hidden = !index;
    list.scrollTop = 0;
    validate();
  }

  function useIndex(newIndex) {
    revision++;
    index = newIndex;
    start = 0;
    rows = suggestPaths(manifest, index);
    status.textContent = index ? '已选「' + index.root + '」。请核对它与上方目录一致，文件大小相同不能证明内容相同。' :
      '默认原片都在同一目录。可手填相对路径，或选择对应目录按文件名和大小重新匹配。只在本机读取文件名和大小。';
    render();
  }
  picker.onchange = () => {
    try {
      if (picker.files.length) useIndex(folderIndex(picker.files, windows));
    } catch (error) {
      status.textContent = error.message + ' 仍使用上次的匹配结果。';
    } finally {
      picker.value = '';
    }
  };
  reset.onclick = () => useIndex(null);
  prev.onclick = () => { start -= pageSize; render(); };
  next.onclick = () => { start += pageSize; render(); };
  useIndex(null);
  panel.hidden = false;
  panel.scrollIntoView({block: 'nearest'});
  return {
    get revision() { return revision; },
    signature: JSON.stringify(manifest),
    paths() {
      const issues = validate();
      if (issues.size) {
        const first = issues.keys().next().value;
        start = Math.floor(rows.indexOf(first) / pageSize) * pageSize;
        render();
        const invalid = visible.get(first).input;
        invalid.focus();
        invalid.scrollIntoView({block: 'center'});
        return null;
      }
      return rows.map(row => ({...row, path: relativePath(row.path, windows)}));
    },
    dispose() {
      picker.onchange = prev.onclick = next.onclick = reset.onclick = null;
      picker.value = '';
      panel.hidden = true;
      status.textContent = count.textContent = '';
      list.replaceChildren();
    }
  };
}
