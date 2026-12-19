// A position is 1-based. The board ID, selection and custom suffix stay together.
export function addReordering(article, doc, position, move) {
  article.dataset.position = position;
  article.dataset.file = doc.id;
  if (doc.count === 1) return;
  const grip = document.createElement('span');
  grip.className = 'grip';
  grip.tabIndex = 0;
  grip.setAttribute('role', 'spinbutton');
  grip.setAttribute('aria-label', '原画板 ' + doc.order[position - 1] + ' 的位置');
  grip.setAttribute('aria-valuemin', 1);
  grip.setAttribute('aria-valuemax', doc.count);
  grip.setAttribute('aria-valuenow', position);
  grip.title = '拖动排序，或按方向键移动，Home / End 移到首尾';
  if (doc.order[position - 1] !== position) grip.textContent = '原 ' + doc.order[position - 1];
  article.append(grip);
  grip.onkeydown = e => {
    const to = {
      ArrowLeft: position - 1, ArrowUp: position - 1, Home: 1,
      ArrowRight: position + 1, ArrowDown: position + 1, End: doc.count,
    }[e.key];
    if (to == null) return;
    e.preventDefault();
    e.stopPropagation();
    if (to >= 1 && to <= doc.count && to !== position) move(doc, position, to);
  };
  article.ondragstart = e => e.preventDefault();
  article.onpointerdown = start => {
    if (!start.isPrimary || start.button !== 0) return;
    // Keep touch scrolling available on the rest of the preview.
    if (!start.target.closest(start.pointerType === 'touch' ? '.grip' : '.grip, .thumb')) return;
    const controller = new AbortController();
    const opts = {signal: controller.signal};
    let active = false, target;
    function hover(e) {
      if (e.pointerId !== start.pointerId) return;
      if (!active) {
        if (Math.hypot(e.clientX - start.clientX, e.clientY - start.clientY) < 5) return;
        active = true;
        article.setPointerCapture(e.pointerId);
        article.classList.add('moving');
      }
      const hit = document.elementFromPoint(e.clientX, e.clientY)?.closest('article[data-position]');
      if (hit === target) return;
      target?.classList.remove('destination');
      target = hit !== article && hit?.dataset.file === String(doc.id) ? hit : null;
      target?.classList.add('destination');
    }
    function finish(e) {
      if (e.pointerId != null && e.pointerId !== start.pointerId) return;
      controller.abort();
      article.classList.remove('moving');
      target?.classList.remove('destination');
      if (active && e.type === 'pointerup') {
        // Dropping on a checkbox label must never toggle it or open a row.
        const block = click => { click.preventDefault(); click.stopImmediatePropagation(); };
        document.addEventListener('click', block, true);
        setTimeout(() => document.removeEventListener('click', block, true), 0);
        if (target) move(doc, position, Number(target.dataset.position));
      }
    }
    document.addEventListener('pointermove', hover, opts);
    document.addEventListener('pointerup', finish, opts);
    document.addEventListener('pointercancel', finish, opts);
    document.addEventListener('keydown', e => {
      if (e.key === 'Escape') finish(e);
    }, opts);
  };
}
