// Окно подтверждения поверх страницы. Живёт отдельным узлом в document.body (карточка агента — свой слой наложения, внутри неё окно перекрывали бы соседи).
// Esc, щелчок по затемнению и «Отмена» закрывают его (onClose решает, можно ли); при открытии фокус уходит в окно, при закрытии возвращается тому, кто открыл.
import { html } from '/ui/kit.js';
import { render } from 'preact';
import { useEffect, useRef } from 'preact/hooks';

export function Modal({ title, onClose, children, actions }) {
  const host = useRef(null); const close = useRef(onClose); close.current = onClose;
  useEffect(() => {
    const opener = document.activeElement, node = document.createElement('div'); node.className = 'cmodal-host';
    document.body.appendChild(node); host.current = node;
    const esc = e => { if (e.key === 'Escape') { e.stopImmediatePropagation(); e.preventDefault(); close.current(); } };
    addEventListener('keydown', esc, true);
    return () => {
      removeEventListener('keydown', esc, true); render(null, node); node.remove(); host.current = null;
      if (opener && opener.focus && document.contains(opener)) opener.focus();
    };
  }, []);
  useEffect(() => {                                           // after every render of the owner: draw the current content into the body node
    const node = host.current; if (!node) return;
    const first = !node.firstChild;
    render(html`<div class="cmodal-bg" id="modal" onClick=${e => { if (e.target === e.currentTarget) close.current(); }}>
      <div class="cmodal" id="modal-dialog" role="dialog" aria-modal="true" aria-label=${title} tabindex="-1">
        <h3>${title}</h3><div class="cmodal-body">${children}</div><div class="row cmodal-actions">${actions}</div></div></div>`, node);
    if (first) { const d = node.querySelector('#modal-dialog'); if (d) d.focus(); }
  });
  return null;
}
