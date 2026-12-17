// Обычное окно поверх страницы: затемнение, заголовок, тело и ряд кнопок. Esc, щелчок по затемнению и «Отмена» закрывают его (onClose решает, можно ли).
import { html } from '/ui/kit.js';
import { useEffect } from 'preact/hooks';

export function Modal({ title, onClose, children, actions }) {
  useEffect(() => {
    const f = e => { if (e.key === 'Escape') { e.stopImmediatePropagation(); e.preventDefault(); onClose(); } };
    addEventListener('keydown', f, true); return () => removeEventListener('keydown', f, true);
  }, [onClose]);
  return html`<div class="modal-ov" id="modal" onClick=${e => { if (e.target === e.currentTarget) onClose(); }}>
    <div class="modal" role="dialog" aria-modal="true" aria-label=${title}>
      <h3>${title}</h3><div class="modal-body">${children}</div><div class="row modal-actions">${actions}</div></div></div>`;
}
