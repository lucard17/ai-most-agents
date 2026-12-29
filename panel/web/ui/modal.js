// Окно подтверждения внутри карточки одной сессии: затемняет только само окно информации этой сессии (карточку в слоте или боковую), остальное окно работает.
// Живёт отдельным узлом в самой карточке (`.slotcard` слота либо `.drawerwrap`; прокручивается внутренний `.drawer`, поэтому затемнение не уезжает); нет контейнера — в document.body на всё окно.
// Esc, щелчок по затемнению и «Отмена» закрывают его (onClose решает, можно ли); при открытии фокус уходит в окно, при закрытии возвращается тому, кто открыл.
import { html } from '/ui/kit.js';
import { render } from 'preact';
import { useEffect, useRef } from 'preact/hooks';

export function Modal({ title, onClose, children, actions, className = '' }) {
  const host = useRef(null); const anchor = useRef(null); const close = useRef(onClose); close.current = onClose;
  useEffect(() => {
    const opener = document.activeElement, node = document.createElement('div'); node.className = 'cmodal-host';
    const slot = anchor.current && anchor.current.closest('.slotcard'), wrap = anchor.current && anchor.current.closest('.drawerwrap');
    const scope = slot || wrap;               // the session's own tab; without one — the whole window
    if (scope) node.classList.add('scoped');
    (scope || document.body).appendChild(node); host.current = node;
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
      <div class=${'cmodal' + (className ? ' ' + className : '')} id="modal-dialog" role="dialog" aria-modal="true" aria-label=${title} tabindex="-1">
        <h3>${title}</h3><div class="cmodal-body">${children}</div><div class="row cmodal-actions">${actions}</div></div></div>`, node);
    if (first) {                                                   // the focus goes into the window: to its first field (a question with an input), else to the window itself
      const f = node.querySelector('.cmodal-body input, .cmodal-body textarea, .cmodal-body select') || node.querySelector('#modal-dialog');
      if (f) f.focus();
    }
  });
  return html`<i class="cmodal-anchor" ref=${anchor} hidden></i>`;
}
