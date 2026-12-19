/* PDF.js runs parsing in one shared worker. Do not retain a PDFDocument for every
   file in a directory. Keep the counts and a bounded cache of rendered previews. */
const base = new URL('./vendor/pdfjs/', import.meta.url);
let engine;
async function loadEngine() {
  const pdf = await import('./vendor/pdfjs/build/pdf.min.mjs');
  pdf.GlobalWorkerOptions.workerSrc = new URL('build/pdf.worker.min.mjs', base).href;
  const worker = new pdf.PDFWorker();
  await worker.promise;
  return { pdf, worker };
}

// Start fetching the parser while the native file chooser is open.
export function warmReader() {
  engine ??= loadEngine();
  engine.catch(() => { engine = null; });
}

async function read(file, action) {
  const {pdf, worker} = await (engine ??= loadEngine());
  const range = new pdf.PDFDataRangeTransport(file.size, null);
  let closed = false;
  range.abort = () => { closed = true; };
  range.requestDataRange = async (start, end) => {
    try {
      const bytes = await file.slice(start, end).arrayBuffer();
      if (!closed) range.onDataRange(start, new Uint8Array(bytes));
    } catch {
      // The file may have been moved or changed after it was picked.
      if (!closed) await task.destroy();
    }
  };
  const task = pdf.getDocument({
    worker, range, disableAutoFetch: true, disableStream: true, disableWorkerRendering: true,
    cMapUrl: new URL('cmaps/', base).href, standardFontDataUrl: new URL('standard_fonts/', base).href,
    wasmUrl: new URL('wasm/', base).href, iccUrl: new URL('iccs/', base).href,
    useWorkerFetch: true, canvasMaxAreaInBytes: 32 * 1024 * 1024,
  });
  try {
    return await action(await task.promise);
  } finally {
    closed = true;
    await task.destroy();
  }
}

const pending = [];
let reading = 0;
export function inspect(doc, done) {
  pending.push({doc, done});
  drain();
}

async function countBoards(doc) {
  if (!doc.file.size) throw Error('空文件');
  return read(doc.file, async pdf => {
    if (pdf.numPages > 200) throw Error('超过 200 个画板');
    if (pdf.numPages === 1) {
      const page = await pdf.getPage(1);
      const text = await page.getTextContent();
      if (/without pdf content/i.test(text.items.map(it => it.str).join(' '))) {
        throw Error('请在 Illustrator 中启用「创建 PDF 兼容文件」后保存');
      }
    }
    return pdf.numPages;
  });
}

async function drain() {
  if (reading >= 3) return;
  reading++;
  try {
    while (pending.length) {
      const {doc, done} = pending.shift();
      if (doc.removed) continue;
      try {
        doc.count = await countBoards(doc);
      } catch (error) {
        doc.error = error.name === 'PasswordException' ? '文件已加密' :
          error.message.startsWith('超过') || error.message.startsWith('请在') ? error.message :
          '无法读取，请检查文件或尝试服务器预览';
      }
      if (!doc.removed) done(doc);
    }
  } finally {
    reading--;
  }
}

const thumbnails = new Map();
const cacheKey = (doc, i) => doc.id + '/' + i;
export function forget(doc) {
  doc.removed = true;
  for (let i = 1; i <= doc.count; i++) thumbnails.delete(cacheKey(doc, i));
}

function remember(doc, board) {
  if (doc.removed) return;
  const key = cacheKey(doc, board.index);
  thumbnails.delete(key);
  thumbnails.set(key, board);
  if (thumbnails.size > 144) thumbnails.delete(thumbnails.keys().next().value);
}

async function draw(pdf, index) {
  const page = await pdf.getPage(index);
  const {width, height} = page.getViewport({scale: 1});
  const viewport = page.getViewport({scale: Math.min(740 / width, 400 / height)});
  const canvas = document.createElement('canvas');
  canvas.width = Math.ceil(viewport.width);
  canvas.height = Math.ceil(viewport.height);
  try {
    await page.render({canvas, viewport}).promise;
    return {
      index, width: +(width * 25.4 / 72).toFixed(1), height: +(height * 25.4 / 72).toFixed(1),
      src: canvas.toDataURL('image/png'),
    };
  } finally {
    canvas.width = canvas.height = 0;
    page.cleanup();
  }
}

// Only an explicit retry sends a file to the existing server preview endpoint.
export async function serverPreview(doc, start = 0) {
  const data = new FormData();
  data.append('file', doc.file);
  data.append('start', start);
  const res = await fetch('preview', {method: 'POST', body: data});
  const result = await res.json().catch(() => ({}));
  if (!res.ok || !result.count) throw Error(result.error || '服务器无法预览该文件');
  doc.server = true;
  doc.count = result.count;
  doc.error = '';
  for (const item of result.boards) {
    remember(doc, {...item, src: 'data:image/png;base64,' + item.image});
  }
}

const targets = new Map();
const observer = new IntersectionObserver(entries => {
  for (const entry of entries) {
    const request = targets.get(entry.target);
    if (request) request.visible = entry.isIntersecting;
  }
  schedule();
}, {rootMargin: '100px'});

function show(request, board) {
  const {node, size} = request;
  observer.unobserve(node);
  targets.delete(node);
  if (!board) {
    node.textContent = '预览不可用';
    size.textContent = '画板 ' + request.i;
    return;
  }
  const img = new Image();
  img.alt = '画板 ' + board.index;
  img.src = board.src;
  node.replaceChildren(img);
  size.textContent = board.width + ' × ' + board.height + ' mm';
}

export function preview(doc, i, node, size) {
  const request = {doc, i, node, size};
  const cached = thumbnails.get(cacheKey(doc, i));
  if (cached) return show(request, cached);
  targets.set(node, request);
  observer.observe(node);
}

export function detach(container) {
  for (const node of targets.keys()) {
    if (!container.contains(node)) continue;
    targets.delete(node);
    observer.unobserve(node);
  }
}

function visible(doc) {
  return [...targets.values()].filter(r => r.visible && r.node.isConnected && (!doc || r.doc === doc));
}

const rendering = new Set();
function schedule() {
  for (const {doc} of visible()) {
    if (rendering.size >= 2) break;
    if (rendering.has(doc) || doc.removed) continue;
    rendering.add(doc);
    renderVisible(doc).finally(() => {
      rendering.delete(doc);
      schedule();
    });
  }
}

async function renderVisible(doc) {
  async function render(pdf) {
    while (!doc.removed) {
      const request = visible(doc)[0];
      if (!request) break;
      const {i} = request;
      let board = thumbnails.get(cacheKey(doc, i));
      if (!board) {
        try {
          if (doc.server) {
            await serverPreview(doc, Math.floor((i - 1) / 12) * 12);
            board = thumbnails.get(cacheKey(doc, i));
          } else {
            board = await draw(pdf, i);
            remember(doc, board);
          }
        } catch {
          // A damaged page shouldn't prevent selecting the rest of the file.
        }
      }
      for (const target of targets.values()) {
        if (target.doc === doc && target.i === i) show(target, board);
      }
    }
  }
  try {
    if (doc.server) await render();
    else await read(doc.file, render);
  } catch {
    for (const request of visible(doc)) show(request);
  }
}
