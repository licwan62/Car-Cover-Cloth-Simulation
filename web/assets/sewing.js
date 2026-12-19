const field = id => document.getElementById(id);
const statusLine = field('status');
let selected = [];
let directory = false;

function choose(input, other, fromFolder) {
  if (!input.files.length) return;
  other.value = '';
  directory = fromFolder;
  selected = Array.from(input.files).filter(file => {
    if (!/\.svg$/i.test(file.name)) return false;
    return !fromFolder || (!/_sewing/i.test(file.name) &&
      !/(^|\/)SVG\/(缝纫版型|视图|备份)\//i.test(file.webkitRelativePath));
  });
  field('export').disabled = !selected.length;
  statusLine.textContent = selected.length === 1 ? selected[0].name : '已选 ' + selected.length + ' 个 SVG 文件';
}
field('files').onchange = () => choose(field('files'), field('folder'), false);
field('folder').onchange = () => choose(field('folder'), field('files'), true);

field('convert').onsubmit = async event => {
  event.preventDefault();
  const files = selected.slice();
  const form = new FormData();
  form.append('front', field('front').value);
  form.append('scale', field('scale').value);
  for (const file of files) {
    form.append('files', file, directory ? file.webkitRelativePath : file.name);
  }
  const name = files.length === 1 ? files[0].name.replace(/\.svg$/i, '_sewing.svg') : '缝纫版型.zip';
  const button = field('export');
  button.disabled = true;
  field('files').disabled = field('folder').disabled = true;
  try {
    if (files.length > 100 || files.reduce((n, f) => n + f.size, 0) > 60 * 1024 * 1024)
      throw Error('每次最多 100 个文件、60 MB，请分次导出');
    if (!(Number(field('scale').value) > 0)) throw Error('画布倍率必须大于零');
    const handle = window.showSaveFilePicker && await window.showSaveFilePicker({suggestedName: name});
    statusLine.textContent = '正在生成缝纫版型…';
    const response = await fetch('export', {method: 'POST', body: form});
    if (!response.ok) {
      const message = await response.json().catch(() => ({}));
      throw Error(message.error || '导出失败（HTTP ' + response.status + '）');
    }
    const blob = await response.blob();
    if (handle) {
      const stream = await handle.createWritable();
      await stream.write(blob);
      await stream.close();
    } else {
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url; link.download = name; link.click();
      setTimeout(() => URL.revokeObjectURL(url), 60000);
    }
    const count = response.headers.get('X-Exported-Count');
    statusLine.textContent = count === null ? '已导出 ' + (handle?.name || name) :
      '成功 ' + count + ' / ' + files.length + '，详情见压缩包内的 batch_report.json';
  } catch (error) {
    statusLine.textContent = error.name === 'AbortError' ? '已取消保存' : error.message;
  } finally {
    button.disabled = false;
    field('files').disabled = field('folder').disabled = false;
  }
};
