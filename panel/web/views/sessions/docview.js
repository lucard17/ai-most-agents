// Просмотр документа: вкладка документа (DocTab) и оверлей поверх терминала (DocOverlay — файл из ответа агента по ссылке
// в терминале). /api/doc (для удалённого агента — со своим узлом), markdown с таблицами и Mermaid (ui/mermaid.js),
// исходник с номерами строк и переходом к строке, относительные ссылки от каталога документа.
import { html, enc } from '/ui/kit.js';
import { useState, useEffect, useRef } from 'preact/hooks';
import { md } from '/ui/md.js';
import { renderMermaid } from '/ui/mermaid.js';
import { openLink } from '/views/sessions/links.js';

export const isMd = p => /\.(md|markdown)$/i.test(String(p || ''));

// GET /api/doc?path=…[&node=…], опрос раз в 10 с при видимой вкладке; d — только для текущего (path, node).
export function useDoc(path, node) {
  const key = String(path || '') + '\n' + String(node || '');
  const [st, setSt] = useState({ key: '', d: null }); const [err, setErr] = useState('');
  const load = async () => {
    try {
      const r = await fetch(node ? '/api/doc?path=' + enc(path) + '&node=' + enc(node) : '/api/doc?path=' + enc(path));
      const j = await r.json(); setSt({ key, d: j }); setErr('');
    } catch { setErr('ошибка запроса к панели'); }
  };
  useEffect(() => {
    setSt({ key, d: null }); setErr(''); load();
    const t = setInterval(() => { if (!document.hidden) load(); }, 10000); const vis = () => { if (!document.hidden) load(); };
    document.addEventListener('visibilitychange', vis);
    return () => { clearInterval(t); document.removeEventListener('visibilitychange', vis); };
  }, [key]);
  return [st.key === key ? st.d : null, err, load];
}

// Исходник: строки с номерами; строка line подсвечивается и прокручивается в центр. Очень большие файлы — простой <pre>.
function Source({ content, line }) {
  const ref = useRef(null);
  const lines = String(content || '').split('\n');
  const big = lines.length > 20000;
  useEffect(() => { const el = ref.current; if (!el || !line || big) return; const x = el.querySelector('[data-ln="' + line + '"]'); if (x) x.scrollIntoView({ block: 'center' }); }, [content, line, big]);
  if (big) return html`<pre class="doc-pre doc-src-big" ref=${ref}>${content}</pre>`;
  return html`<div class="doc-src" ref=${ref}>${lines.map((t, i) => html`<div key=${i} data-ln=${i + 1} class=${'ls' + (line === i + 1 ? ' hl' : '')}><span class="ln-n">${i + 1}</span><span class="ln-t">${t || ' '}</span></div>`)}</div>`;
}

// Тело документа: markdown (рендер ui/md.js + Mermaid) или исходник. onOpenDoc(path, line) — клик по относительной ссылке.
export function DocBody({ d, path, line = 0, src = false, onOpenDoc }) {
  const box = useRef(null);
  const rendered = isMd(path) && !src;
  const content = d && !d.error && typeof d.content === 'string' ? d.content : '';
  useEffect(() => { if (rendered && box.current) renderMermaid(box.current); }, [content, path, rendered]);
  if (!d) return html`<div class="dim doc-err">загрузка…</div>`;
  if (d.error) return html`<div class="bad doc-err">${d.error}</div>`;
  if (rendered) return html`<div class="md" ref=${box} dangerouslySetInnerHTML=${{ __html: md(content, path) }} onClick=${e => {
    const ext = e.target.closest && e.target.closest('a[href]');
    const h = ext && ext.getAttribute('href');
    if (ext && /^https?:/i.test(h || '')) { e.preventDefault(); openLink(h); return; }   // http(s) — через панель (POST /api/open)
    const a = e.target.closest && e.target.closest('a[data-doc]');
    if (a) { e.preventDefault(); onOpenDoc && onOpenDoc(a.getAttribute('data-doc'), +(a.getAttribute('data-line') || 0)); }
  }} />`;
  return html`<${Source} content=${content} line=${line} />`;
}

const stamp = d => d && d.mtime ? new Date(d.mtime * 1000).toLocaleString('ru-RU', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }) : '';

// Оверлей файла поверх терминала слота (iframe терминала не размонтируется — фокус, прокрутка и набранный ввод живы).
// Esc или «← Назад» закрывают (onClose → назад к терминалу); относительная ссылка ведёт в этом же оверлее (onNav).
export function DocOverlay({ ov, node = '', top = 34, onClose, onNav, onToTab }) {
  const [d, err, load] = useDoc(ov.path, node);
  const root = useRef(null); const closeRef = useRef(onClose); closeRef.current = onClose;
  const mdFile = isMd(ov.path);
  const src = !mdFile || ov.src === 1 || ov.line > 0;
  useEffect(() => { try { root.current && root.current.focus(); } catch { } return () => { try { dispatchEvent(new Event('termrefocus')); } catch { } }; }, []);
  useEffect(() => {
    const h = e => {
      if (e.key !== 'Escape' || e.repeat || e.defaultPrevented) return;
      if (document.querySelector('.menu, .cmodal-bg, .modal-bg')) return;
      e.preventDefault(); e.stopPropagation(); if (closeRef.current) closeRef.current();
    };
    addEventListener('keydown', h, true);
    return () => removeEventListener('keydown', h, true);
  }, []);
  const real = (d && d.path) || ov.path;
  const openDoc = (p, line) => onNav && onNav({ path: p, line: line || 0, src: line ? 1 : 0 });
  const toggleSrc = () => onNav && onNav(src ? { src: 0, line: 0 } : { src: 1, line: ov.line || 0 });
  const at = stamp(d);
  return html`<div class="doc-ov" ref=${root} tabindex="-1" style=${'top:' + top + 'px'} onClick=${e => e.stopPropagation()}>
    <div class="doc doc-ov-doc">
      <div class="doc-meta doc-ov-meta">
        <button class="btn inline doc-ov-back" title="вернуться к терминалу (Esc)" onClick=${e => { e.stopPropagation(); onClose && onClose(); }}>← Назад</button>
        <span class="p" title=${real}>${ov.path}</span>
        ${ov.line > 0 ? html`<span class="badge bd doc-ov-line" title="переход к строке">стр. ${ov.line}</span>` : null}
        ${d && d.size != null ? html`<span>${d.size} Б</span>` : null}${at ? html`<span title="изменён">${at}</span>` : null}
        ${mdFile ? html`<button class="btn inline doc-ov-src" title=${src ? 'показать отрендеренный markdown' : 'показать исходник'} onClick=${e => { e.stopPropagation(); toggleSrc(); }}>${src ? 'Просмотр' : 'Исходник'}</button>` : null}
        <button class="ibtn doc-ov-tab" title="открыть отдельной вкладкой документа в этом слоте" onClick=${e => { e.stopPropagation(); onToTab && onToTab(real); }}>⧉</button>
        <button class="ibtn doc-re" title="перечитать файл" onClick=${e => { e.stopPropagation(); load(); }}>↻</button>
      </div>
      ${err ? html`<div class="bad doc-err">${err}</div>` : html`<${DocBody} d=${d} path=${real} line=${ov.line || 0} src=${src} onOpenDoc=${openDoc} />`}
    </div>
  </div>`;
}
