// Mermaid для markdown в панели: библиотека грузится лениво (/vendor/mermaid.min.js) только когда в тексте есть схема;
// securityLevel strict — разметка и ссылки внутри схем обезвреживаются (DOMPurify в сборке), HTML-подписи выключены.
let loading = null; let seq = 0;

function load() {
  if (typeof window === 'undefined') return Promise.reject(new Error('нет window'));
  if (window.mermaid && window.mermaid.initialize) return Promise.resolve(window.mermaid);
  if (loading) return loading;
  loading = new Promise((res, rej) => {
    const s = document.createElement('script'); s.src = '/vendor/mermaid.min.js'; s.async = true;
    s.onload = () => { try {
      const m = window.mermaid; if (!m) return rej(new Error('mermaid не загрузился'));
      m.initialize({ startOnLoad: false, securityLevel: 'strict', theme: 'dark', flowchart: { htmlLabels: false }, sequence: { useMaxWidth: false }, fontFamily: 'inherit' });
      res(m);
    } catch (e) { rej(e); } };
    s.onerror = () => { loading = null; rej(new Error('mermaid не загрузился')); };
    document.head.appendChild(s);
  });
  return loading;
}

function fail(el, why) {
  el.classList.add('md-mermaid-err');
  el.title = String(why || '');
  const note = document.createElement('div'); note.className = 'mmd-err'; note.textContent = 'схема Mermaid не разобрана';
  el.appendChild(note);
}

// Отрисовать все ещё не обработанные <pre class="md-mermaid"> внутри root (id схемы — уникальный).
export async function renderMermaid(root) {
  if (!root) return;
  const nodes = root.querySelectorAll('pre.md-mermaid:not([data-mmd])');
  if (!nodes.length) return;
  for (const n of nodes) n.setAttribute('data-mmd', '1');
  let m; try { m = await load(); } catch (e) { for (const n of nodes) fail(n, e && e.message); return; }
  for (const n of nodes) {
    if (!n.isConnected) continue;
    const src = n.textContent || '';
    try {
      const ok = await m.parse(src, { suppressErrors: true });
      if (ok === false) { fail(n, 'синтаксис'); continue; }
      const { svg } = await m.render('mmd-' + Date.now().toString(36) + '-' + (++seq), src);
      n.innerHTML = svg; n.classList.add('md-mermaid-done');
    } catch (e) { fail(n, e && e.message); }
  }
}
