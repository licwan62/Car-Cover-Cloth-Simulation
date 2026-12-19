import {inspect, preview, detach, serverPreview, warmReader, forget} from './reader.js';
import {download, maxBytes, labelFor} from './export.js';
import {addReordering} from './reorder.js';

const $ = id => document.getElementById(id);
const docs = [];
const fileKeys = new Set();
const pageSize = 12, columnSize = 8;
let nextId = 0, current = null, filtered = [], scope = [], ready = [];
let rowStart = 0, colStart = 0, editing = null, editStart = 0, exporting = false;
const matrix = document.querySelector('.matrix');
const small = matchMedia('(max-width: 700px)');

function el(tag, text, cls) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (cls) node.className = cls;
  return node;
}

function button(text, action, cls) {
  const node = el('button', text, cls);
  node.type = 'button';
  node.onclick = action;
  return node;
}

function notify(message = '', error = false) {
  $('status').textContent = message;
  $('notice').classList.toggle('error', error);
  $('notice').hidden = !message;
}
$('notice').querySelector('button').onclick = () => notify();

function fileEntry(doc) {
  const entry = el('div', null, 'file-entry');
  const select = button(null, () => browse(doc), 'file');
  const count = el('small');
  select.title = doc.path;
  select.append(el('span', doc.file.name), count);
  const remove = button('×', () => removeFile(doc), 'icon');
  remove.setAttribute('aria-label', '移除 ' + doc.path);
  entry.append(select, remove);
  doc.entry = entry;
  doc.counter = count;
  return entry;
}

function removeFile(doc) {
  forget(doc);
  fileKeys.delete(doc.key);
  docs.splice(docs.indexOf(doc), 1);
  browse(doc === current ? null : current);
}

function importFiles(files) {
  let added = 0, skipped = 0, large = 0;
  for (const file of files) {
    if (!/\.(ai|pdf)$/i.test(file.name)) continue;
    const path = file.webkitRelativePath || file.name;
    const key = JSON.stringify([path, file.size, file.lastModified]);
    if (fileKeys.has(key)) { skipped++; continue; }
    if (file.size > maxBytes) { large++; continue; }
    const doc = {
      id: ++nextId, file, path, key, count: 0, error: '',
      selected: new Set(), labels: new Map(),
    };
    fileKeys.add(key);
    docs.push(doc);
    fileEntry(doc);
    added++;
    inspect(doc, onRead);
  }
  if (added) {
    $('search').value = '';
    browse(null);
  }
  const notes = [];
  if (skipped) notes.push('已跳过 ' + skipped + ' 个重复文件');
  if (large) notes.push(large + ' 个文件超过 60 MB，已跳过');
  if (!added && !notes.length) notes.push('请选择 AI 或 PDF 文件');
  notify(notes.join('，'), !!large || !added);
}

let refreshFrame = 0, redraw = false;
function onRead(doc) {
  if (doc.count && !doc.order) doc.order = Array.from({length: doc.count}, (_, i) => i + 1);
  if (scope.includes(doc)) redraw ||= scope.slice(rowStart, rowStart + pageSize).includes(doc);
  if (refreshFrame) return;
  refreshFrame = requestAnimationFrame(() => {
    refreshFrame = 0;
    const before = columns;
    recalculate();
    if (redraw || before !== columns) renderTable();
    redraw = false;
    update();
  });
}

function browse(doc) {
  current = doc;
  if (!doc) $('files').scrollTop = 0;
  const query = $('search').value.trim().toLowerCase();
  filtered = docs.filter(d => d.path.toLowerCase().includes(query));
  scope = current ? [current] : filtered;
  $('files').replaceChildren(...filtered.map(d => d.entry));
  $('overview').textContent = query ? '搜索结果（' + filtered.length + '）' : '全部文件';
  $('overview').setAttribute('aria-current', String(!current));
  for (const d of filtered) d.entry.setAttribute('aria-current', String(current === d));
  $('fileCount').textContent = docs.length;
  $('reset').hidden = $('overview').hidden = $('panel').hidden = !docs.length;
  $('empty').hidden = !!docs.length;
  $('fileHint').hidden = !!filtered.length;
  $('fileHint').textContent = docs.length ? '没有匹配的文件' : '尚未添加文件';
  rowStart = colStart = 0;
  matrix.scrollTo(0, 0);
  recalculate();
  renderTable();
  update();
}

let columns = 0;
function recalculate() {
  ready = scope.filter(d => d.count);
  columns = ready.reduce((max, d) => Math.max(max, d.count), 0);
}

function box(label, action) {
  const node = el('input');
  node.type = 'checkbox';
  node.setAttribute('aria-label', label);
  node.onchange = () => {
    action(node.checked);
    update();
  };
  return node;
}

function check(node, count, max) {
  node.checked = !!max && count === max;
  node.indeterminate = count > 0 && count < max;
}

function setOne(doc, i, select) {
  if (select) doc.selected.add(i);
  else doc.selected.delete(i);
}

function setFile(doc, select) {
  doc.selected.clear();
  if (select) for (let i = 1; i <= doc.count; i++) doc.selected.add(i);
}

function moveBoard(doc, from, to) {
  if (from === to || !Number.isInteger(to) || to < 1 || to > doc.count) return;
  const [id] = doc.order.splice(from - 1, 1);
  doc.order.splice(to - 1, 0, id);
  if (editing) editStart = Math.floor((to - 1) / pageSize) * pageSize;
  else colStart = Math.floor((to - 1) / columnSize) * columnSize;
  renderTable();
  if (editing) renderDetail();
  else update();
  const container = editing ? $('editor') : $('boards');
  const grip = container.querySelector('[data-file="' + doc.id + '"][data-position="' + to + '"] .grip');
  grip?.focus({preventScroll: true});
  grip?.closest('article').scrollIntoView({block: 'nearest', inline: 'nearest'});
}

function board(doc, position, detail = false) {
  const i = doc.order[position - 1];
  const article = el('article', null, detail ? '' : 'board');
  const select = box(doc.path + ' 画板 ' + i, checked => setOne(doc, i, checked));
  select.dataset.board = i;
  const thumb = el('span', '预览中…', 'thumb');
  const size = el('small', '画板 ' + position);
  const label = el('label', null, detail ? '' : 'preview');
  select.id = (detail ? 'edit-' : 'pick-') + doc.id + '-' + i;
  if (detail) {
    const image = el('label');
    image.htmlFor = select.id;
    image.append(thumb);
    const field = el('label', '分片后缀');
    const input = el('input');
    input.type = 'text';
    input.value = labelFor(doc, i);
    input.maxLength = 100;
    input.oninput = () => doc.labels.set(i, input.value);
    field.append(input);
    const fields = el('div', null, 'group fields');
    fields.append(field);
    label.append(select, el('strong', '画板 ' + position), size);
    if (doc.count > 1) {
      const move = el('label', '移至');
      const number = el('input');
      number.type = 'number';
      number.min = 1;
      number.max = doc.count;
      number.value = position;
      number.onchange = () => {
        if (!number.value || !number.validity.valid) number.value = position;
        else moveBoard(doc, position, number.valueAsNumber);
      };
      number.onkeydown = e => {
        if (e.key === 'Enter') number.blur();
      };
      move.append(number);
      fields.append(move);
    }
    article.append(label, image, fields);
  } else {
    label.append(select, thumb, size);
    article.append(label);
  }
  addReordering(article, doc, position, moveBoard);
  preview(doc, i, thumb, size);
  return article;
}

function header(i) {
  const th = el('th'), label = el('label', i ? '画板 ' + i : '文件');
  th.scope = 'col';
  const select = box(i ? '跨文件选择画板 ' + i : '全选当前范围', checked => {
    for (const d of ready) {
      if (!i) setFile(d, checked);
      else if (d.count >= i) setOne(d, d.order[i - 1], checked);
    }
  });
  select.dataset.column = i;
  label.prepend(select);
  th.append(label);
  return th;
}

function fileRow(doc, end) {
  const row = el('tr'), cell = el('td'), source = el('div', null, 'source');
  row.dataset.id = doc.id;
  const title = button(null, () => openDetail(doc, title), 'name');
  title.title = doc.path;
  title.setAttribute('aria-label', '查看 ' + doc.path + ' 并编辑分片后缀');
  title.append(el('span', doc.file.name));
  row.append(cell);
  cell.append(source);
  if (!doc.count) {
    title.disabled = true;
    source.append(title);
    const message = el('td', doc.error || '正在读取画板…', doc.error ? 'error' : '');
    message.colSpan = Math.max(1, end - colStart);
    if (doc.error) {
      const retry = button('上传到服务器预览', async () => {
        retry.disabled = true;
        retry.textContent = '正在读取…';
        try { await serverPreview(doc); }
        catch (err) { doc.error = err.message; }
        if (!doc.removed) onRead(doc);
      }, 'text');
      message.append(' ', retry);
    }
    row.append(message);
    return row;
  }
  row.tabIndex = 0;
  row.setAttribute('aria-label', doc.path + '，查看文件详情');
  row.onclick = e => {
    if (!e.target.closest('button,input,label,article')) openDetail(doc, row);
  };
  row.onkeydown = e => {
    if (e.target === row && (e.key === 'Enter' || e.key === ' ')) {
      e.preventDefault();
      openDetail(doc, row);
    }
  };
  const select = box('全选 ' + doc.path, checked => setFile(doc, checked));
  const count = el('small');
  title.append(count);
  const quick = button(null, () => exportFiles(doc), 'text quick');
  const actions = el('div', null, 'file-actions');
  actions.append(title, quick);
  source.append(select, actions);
  row.sync = () => {
    check(select, doc.selected.size, doc.count);
    count.textContent = doc.selected.size + ' / ' + doc.count + ' · 详情';
    quick.textContent = doc.selected.size ? '导出本行所选' : '导出此文件';
    quick.disabled = exporting;
    syncBoards(row, doc);
  };
  for (let i = colStart + 1; i <= end; i++) {
    const td = el('td');
    if (i <= doc.count) td.append(board(doc, i));
    else td.append(el('div', '—', 'missing'));
    row.append(td);
  }
  return row;
}

function pageLinks(nav, label, start, length, limit, move) {
  if (length <= limit) return;
  const back = button('上一页', () => move(start - limit));
  const next = button('下一页', () => move(start + limit));
  back.disabled = start === 0;
  next.disabled = start + limit >= length;
  nav.append(back, el('span', label + ' ' + (1 + start / limit) + ' / ' + Math.ceil(length / limit)), next);
}

function renderTable() {
  const end = Math.min(columns, colStart + columnSize);
  const head = el('tr');
  head.append(header(0));
  for (let i = colStart + 1; i <= end; i++) head.append(header(i));
  if (!end) head.append(el('th', '读取状态'));
  $('columns').replaceChildren(head);
  $('noResults').hidden = !!scope.length;
  const rows = scope.slice(rowStart, rowStart + pageSize);
  const body = $('boards');
  // Preserve loaded rows while counts for other files arrive.
  rows.forEach((doc, index) => {
    const old = body.rows[index];
    const key = [doc.id, colStart, end, doc.order?.join(',')].join('-');
    if (old?.dataset.key === key && doc.count) return;
    const row = fileRow(doc, end);
    row.dataset.key = key;
    if (old) {
      detach(old);
      old.replaceWith(row);
    } else body.append(row);
  });
  while (body.rows.length > rows.length) {
    detach(body.lastChild);
    body.lastChild.remove();
  }
  const nav = $('pages');
  nav.replaceChildren();
  pageLinks(nav, '文件', rowStart, scope.length, pageSize, start => {
    rowStart = start;
    matrix.scrollTop = 0;
    renderTable();
    update();
  });
  pageLinks(nav, '画板', colStart, columns, columnSize, start => {
    colStart = start;
    matrix.scrollLeft = 0;
    renderTable();
    update();
  });
  sizeTable();
}

function sizeTable() {
  const source = small.matches ? 126 : 196;
  const count = Math.min(columnSize, columns - colStart);
  matrix.style.setProperty('--source-width', source + 'px');
  $('boards').parentNode.style.minWidth = (source + count * (small.matches ? 146 : 160)) + 'px';
}
small.addEventListener('change', sizeTable);

function syncBoards(parent, doc) {
  for (const input of parent.querySelectorAll('[data-board]')) {
    input.checked = doc.selected.has(+input.dataset.board);
  }
}

function update() {
  const failed = scope.filter(d => d.error).length;
  const loading = scope.length - ready.length - failed;
  const total = ready.reduce((n, d) => n + d.count, 0);
  const chosen = ready.reduce((n, d) => n + d.selected.size, 0);
  let n = 0, fileCount = 0;
  for (const d of docs) {
    if (d.selected.size) { n += d.selected.size; fileCount++; }
    const label = d.error ? '失败' : d.count ? d.selected.size + '/' + d.count : '…';
    if (d.counter.textContent !== label) {
      d.counter.textContent = label;
      d.counter.className = d.error ? 'error' : d.selected.size ? 'selected' : '';
    }
  }
  $('title').textContent = current ? '当前文件' : $('search').value.trim() ? '搜索结果' : '跨文件选择';
  $('details').textContent = scope.length + ' 个文件 · ' + total + ' 个画板' +
    (loading ? ' · 正在读取 ' + loading + ' 个文件' : '') + (failed ? ' · ' + failed + ' 个无法读取' : '');
  $('total').textContent = '共选 ' + fileCount + ' 个文件 · ' + n + ' 个画板';
  $('scope').textContent = (current ? '仅操作当前文件' : '批量操作覆盖' + (scope.length === docs.length ? '全部文件' : '所有搜索结果')) +
    (n > chosen ? '，另有 ' + (n - chosen) + ' 个画板将一起导出' : '。拖动同一行的画板排序，点击文件名修改后缀。');
  $('download').disabled = $('saveAs').disabled = exporting || (!n && (!total || !!loading));
  $('downloadText').textContent = exporting ? '正在导出…' : n ? '一键导出 (' + n + ')' :
    total ? '导出全部 (' + total + ')' : '一键导出';
  for (const control of $('batch').elements) control.disabled = !total || !!loading;
  $('clear').disabled = !chosen;
  $('all').disabled ||= chosen === total;
  for (const input of $('columns').querySelectorAll('input')) {
    const i = +input.dataset.column;
    if (i) {
      const matching = ready.filter(d => d.count >= i);
      check(input, matching.filter(d => d.selected.has(d.order[i - 1])).length, matching.length);
    } else check(input, chosen, total);
    input.disabled = !total || !!loading;
  }
  for (const row of $('boards').rows) row.sync?.();
  if (editing) {
    syncBoards($('editor'), editing);
    $('fileInfo').textContent = '已选 ' + editing.selected.size + ' / ' + editing.count + ' 个画板';
    $('toggleFile').textContent = editing.selected.size === editing.count ? '清空此文件' : '全选此文件';
    $('restore').disabled = editing.order.every((id, i) => id === i + 1);
    $('downloadFile').disabled = exporting;
    $('downloadFile').textContent = '一键导出本文件' + (editing.selected.size ? '所选' : '全部') +
      ' (' + (editing.selected.size || editing.count) + ') · ' + $('format').value;
  }
}

function applyNumbers(numbers, operation) {
  if (!numbers.some(i => i <= columns)) return notify('当前范围没有这些画板，请检查序号', true);
  let misses = 0;
  for (const doc of ready) {
    if (operation === 'only') doc.selected.clear();
    const matches = numbers.filter(i => i <= doc.count);
    if (matches.length < numbers.length) misses++;
    for (const i of matches) setOne(doc, doc.order[i - 1], operation !== 'remove');
  }
  notify(misses ? misses + ' 个文件缺少部分序号，已跳过不存在的画板' : '');
  update();
}

function numbersFrom(value) {
  const numbers = new Set();
  const parts = value.trim().replace(/\s*[-–—~～]\s*/g, '-').split(/[\s,，、;；]+/);
  for (const part of parts) {
    if (!/^\d+(-\d+)?$/.test(part)) return [];
    const [first, last = first] = part.split('-').map(Number);
    if (first < 1 || first > last || last > 200) return [];
    for (let i = first; i <= last; i++) numbers.add(i);
  }
  return [...numbers];
}

$('batch').onsubmit = e => {
  e.preventDefault();
  const numbers = numbersFrom($('numbers').value);
  if (!numbers.length) return notify('请输入 1 至 200 的画板序号，例如 1, 3-5', true);
  applyNumbers(numbers, $('operation').value);
};
$('first').onclick = () => applyNumbers([1], 'only');
$('all').onclick = $('clear').onclick = e => {
  for (const doc of ready) setFile(doc, e.currentTarget === $('all'));
  notify();
  update();
};

function renderDetail() {
  const doc = editing;
  const editor = $('editor');
  detach(editor);
  editor.replaceChildren();
  for (let i = editStart + 1; i <= Math.min(editStart + pageSize, doc.count); i++) {
    editor.append(board(doc, i, true));
  }
  editor.scrollTop = 0;
  $('editPages').replaceChildren();
  pageLinks($('editPages'), '画板', editStart, doc.count, pageSize, start => {
    editStart = start;
    renderDetail();
  });
  update();
}

let returnFocus;
function openDetail(doc, origin) {
  returnFocus = origin;
  editing = doc;
  editStart = Math.floor(colStart / pageSize) * pageSize;
  if (editStart >= doc.count) editStart = 0;
  $('fileTitle').textContent = doc.file.name;
  $('path').textContent = doc.path + ' · ' + (doc.file.size / 1048576).toFixed(2) + ' MB';
  renderDetail();
  $('detail').showModal();
}
$('toggleFile').onclick = () => {
  setFile(editing, editing.selected.size !== editing.count);
  update();
};
$('restore').onclick = () => {
  editing.order.sort((a, b) => a - b);
  renderTable();
  renderDetail();
};
$('close').onclick = () => $('detail').close();
$('detail').onpointerdown = e => {
  if (e.target === $('detail')) $('detail').close();
};
$('detail').onclose = () => {
  detach($('editor'));
  $('editor').replaceChildren();
  const origin = returnFocus.isConnected ? returnFocus :
    $('boards').querySelector('tr[data-id="' + editing.id + '"]');
  editing = returnFocus = null;
  origin?.focus({preventScroll: true});
};

$('directoryToggle').onclick = () => {
  const toggle = $('directoryToggle');
  const expanded = toggle.getAttribute('aria-expanded') !== 'true';
  toggle.setAttribute('aria-expanded', String(expanded));
  toggle.textContent = expanded ? '收起目录' : '展开目录';
};
$('search').oninput = $('overview').onclick = () => browse(null);
$('reset').onclick = () => {
  if (!confirm('移除全部文件并清空选择？本地原文件不会被删除。')) return;
  for (const doc of docs) forget(doc);
  docs.length = 0;
  fileKeys.clear();
  $('search').value = '';
  notify();
  browse(null);
};
function pickFiles(id) {
  warmReader();
  $(id).click();
}
$('addFiles').onclick = $('dropzone').onclick = () => pickFiles('upload');
$('addDirectory').onclick = () => pickFiles('directory');
$('directory').onchange = $('upload').onchange = e => {
  importFiles(e.target.files);
  e.target.value = '';
};
document.addEventListener('dragover', e => {
  if (!e.dataTransfer.types.includes('Files')) return;
  e.preventDefault();
  $('workbench').classList.add('dragging');
});
document.addEventListener('dragleave', e => {
  if (!e.relatedTarget) $('workbench').classList.remove('dragging');
});
document.addEventListener('drop', e => {
  e.preventDefault();
  $('workbench').classList.remove('dragging');
  if (e.dataTransfer.files.length) importFiles(e.dataTransfer.files);
});

const widthKey = 'artboards.pltWidth';
const validWidth = v => v?.length <= 32 && /^(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)$/.test(v) && Number(v) > 0;
try {
  const saved = localStorage.getItem(widthKey);
  if (validWidth(saved)) $('pltWidth').value = saved;
} catch {}
$('pltWidth').onchange = () => {
  if (!validWidth($('pltWidth').value)) return;
  try { localStorage.setItem(widthKey, $('pltWidth').value); } catch {}
};
let pdfMode = $('mode').value;
$('mode').onchange = () => { pdfMode = $('mode').value; };
$('format').onchange = () => {
  const kind = $('format').value;
  $('mode').disabled = kind !== 'PDF';
  $('mode').value = kind === 'PDF' ? pdfMode : 'split';
  $('widthField').hidden = kind !== 'PLT';
};
$('format').onchange();
async function exportFiles(doc = null, saveAs = false) {
  if (exporting) return;
  const options = {kind: $('format').value, mode: $('mode').value, width: $('pltWidth').value, saveAs};
  if (editing) $('detail').close();
  if (options.kind === 'PLT' && !validWidth(options.width)) return notify('PLT 线宽须为大于 0 的十进制毫米数', true);
  const selected = doc ? [doc] : docs.filter(d => d.selected.size);
  const jobs = selected.some(d => d.selected.size) ? selected :
    (doc ? [doc] : ready).map(d => ({...d, selected: new Set(d.order)}));
  if (!jobs.length) return;
  exporting = true;
  update();
  try {
    await download(jobs, options, notify);
  } catch (error) {
    if (error.name === 'AbortError') notify('已取消保存');
    else notify(error.message, true);
  } finally {
    exporting = false;
    update();
  }
}
$('download').onclick = () => exportFiles();
$('downloadFile').onclick = () => exportFiles(editing);
$('saveAs').hidden = !window.showSaveFilePicker;
$('saveAs').onclick = () => exportFiles(null, true);
browse(null);
