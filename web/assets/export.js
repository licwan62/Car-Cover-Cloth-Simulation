export const maxBytes = 60 * 1024 * 1024;
export const labelFor = (doc, i) => doc.labels.get(i) ?? ('画板 ' + (doc.order.indexOf(i) + 1));
const clean = text => text.trim().replace(/[. ]+$/, '');

function batches(docs, {kind, mode}) {
  const result = [], names = new Set();
  const encoder = new TextEncoder();
  let batch, bytes = 0;
  for (const doc of docs) {
    if (!doc.selected.size) continue;
    const file = doc.file, stem = clean(file.name.replace(/\.[^.]+$/, ''));
    const spec = {}, outputs = [];
    if (mode !== 'split') outputs.push(stem);
    const order = doc.order.filter(i => doc.selected.has(i));
    for (const i of order) {
      const label = labelFor(doc, i).trim();
      if (mode !== 'whole') {
        if (!clean(label) || /[<>:"/\\|?*\x00-\x1f]/.test(label)) {
          throw Error(file.name + ' 的画板 ' + i + ' 后缀无效，请在文件详情中修改');
        }
        outputs.push(stem + '-' + clean(label));
      }
      spec[i] = label;
    }
    const filenames = outputs.map(name => name + '.' + kind.toLowerCase());
    for (const name of filenames) {
      const key = name.toLowerCase();
      if (names.has(key)) throw Error('导出文件重名「' + name + '」，请修改分片后缀或分次导出');
      names.add(key);
    }
    // Allow for multipart boundaries, the filename and the serialized job.
    const size = file.size + encoder.encode(file.name + JSON.stringify([spec, order])).length + 512;
    if (size + 2048 > maxBytes) throw Error(file.name + ' 超过单次上传的 60 MB 限制');
    if (!batch || batch.length === 30 || bytes + size > maxBytes) {
      batch = [];
      result.push(batch);
      bytes = 2048;
    }
    batch.push({file, spec, order, filenames});
    bytes += size;
  }
  return result;
}

function confirmPanels(warnings) {
  const dialog = document.getElementById('panelWarning');
  const list = document.getElementById('panelIssues');
  list.replaceChildren();
  for (const issue of warnings) {
    const box = document.createElement('section');
    const title = document.createElement('strong'), info = document.createElement('p');
    title.textContent = issue.file + ' · 原画板 ' + issue.page;
    const offset = [issue.dx && '水平 ' + issue.dx + ' cm', issue.dy && '垂直 ' + issue.dy + ' cm'].filter(Boolean);
    info.textContent = issue.count + ' 处疑似重复，首处偏移量为' + offset.join('、');
    box.append(title, info);
    if (issue.preview) {
      const img = document.createElement('img');
      img.alt = '疑似重复区域';
      img.src = 'data:image/png;base64,' + issue.preview;
      const figure = document.createElement('figure');
      figure.append(img);
      for (const [x, y, w, h] of issue.boxes) {
        const mark = document.createElement('span');
        Object.assign(mark.style, {left: x+'%', top: y+'%', width: w+'%', height: h+'%'});
        figure.append(mark);
      }
      box.append(figure);
    }
    list.append(box);
  }
  dialog.returnValue = 'cancel';
  return new Promise(resolve => {
    dialog.addEventListener('close', () => {
      list.replaceChildren();
      resolve(dialog.returnValue === 'continue');
    }, {once: true});
    dialog.showModal();
    list.scrollTop = 0;
  });
}

async function request(batch, {kind, mode, width}) {
  const form = new FormData();
  form.append('format', kind);
  form.append('mode', mode);
  if (kind === 'PLT') form.append('plt_width', width);
  form.append('jobs', JSON.stringify(batch.map(job => job.spec)));
  // Numeric keys in a JS object are serialized in ascending order.
  form.append('orders', JSON.stringify(batch.map(job => job.order)));
  for (const job of batch) form.append('files', job.file);
  form.append('check_panels', '1');
  let res = await fetch('export', {method: 'POST', body: form});
  if (res.status === 409) {
    const {warnings} = await res.json();
    if (!warnings?.length) throw Error('画板检查失败，请重新导出');
    if (!await confirmPanels(warnings)) throw new DOMException('已取消导出', 'AbortError');
    form.delete('check_panels');
    res = await fetch('export', {method: 'POST', body: form});
  }
  if (!res.ok) {
    const json = await res.json().catch(() => ({}));
    throw Error(json.error || (res.status === 401 ? '登录已过期，请重新登录' : '导出请求失败 ' + res.status));
  }
  return res.blob();
}

async function combine(groups, options, notify) {
  const {ZipWriter, ZipReader, BlobReader, BlobWriter} = await import('./vendor/zip/dist/zip-core-external.min.js');
  const zip = new ZipWriter(new BlobWriter('application/zip'), {useWebWorkers: false});
  for (const [i, batch] of groups.entries()) {
    notify('正在导出第 ' + (i + 1) + ' / ' + groups.length + ' 批，完成后合并为一个 ZIP');
    const source = new BlobReader(await request(batch, options));
    if (batch.length === 1 && batch[0].filenames.length === 1) {
      await zip.add(batch[0].filenames[0], source, {level: 0});
      continue;
    }
    const reader = new ZipReader(source, {useWebWorkers: false});
    try {
      for (const entry of await reader.getEntries()) {
        // Copy the compressed bytes without inflating each file in the browser.
        const data = await entry.getData(new BlobWriter(), {passThrough: true});
        await zip.add(entry.filename, new BlobReader(data), {entry, passThrough: true});
      }
    } finally {
      await reader.close();
    }
  }
  return zip.close();
}

export async function download(docs, options, notify) {
  const groups = batches(docs, options);
  const first = groups[0];
  const name = groups.length === 1 && first.length === 1 && first[0].filenames.length === 1 ?
    first[0].filenames[0] : '画板导出.zip';
  const handle = options.saveAs && await window.showSaveFilePicker({suggestedName: name});
  notify('正在生成 ' + options.kind + '…');
  const blob = groups.length === 1 ? await request(first, options) : await combine(groups, options, notify);
  if (handle) {
    const writer = await handle.createWritable();
    await blob.stream().pipeTo(writer);
  } else {
    const url = URL.createObjectURL(blob), a = document.createElement('a');
    a.href = url;
    a.download = name;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
  }
  notify('已导出 ' + name);
}
