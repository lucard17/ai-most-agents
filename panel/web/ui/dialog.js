// Окна человека (подтверждение, вопрос, сообщение) поверх общего Modal (`/ui/modal.js`): один вид и одно поведение у всех
// диалогов панели — Esc и щелчок по затемнению = отмена, фокус в окно и обратно открывшему, Enter = главная кнопка.
// Обещание: dialogConfirm → true/false, dialogPrompt → введённый текст или null (отмена), dialogAlert → true (закрыто).
import { html } from '/ui/kit.js';
import { render } from 'preact';
import { Modal } from '/ui/modal.js';

let seq = 0;

// Один диалог: `body(finish)` — содержимое, `buttons(finish)` — кнопки (главная с data-default), finish(value) закрывает и разрешает обещание.
function show({ title, body, buttons }) {
  const node = document.createElement('div');
  let done = false, finish = () => { };
  const promise = new Promise(resolve => {
    finish = value => {
      if (done) return; done = true;
      removeEventListener('keydown', onKey, true);
      render(null, node); node.remove();
      resolve(value);
    };
  });
  const onKey = e => {
    if (e.key !== 'Enter') return;
    const t = e.target;
    if (t && ['INPUT', 'TEXTAREA', 'SELECT'].includes(t.tagName)) return;      // the field decides (Enter submits the prompt)
    const ok = document.querySelector('.cmodal-host [data-default]:not([disabled])');
    if (ok) { e.preventDefault(); ok.click(); }
  };
  addEventListener('keydown', onKey, true);
  document.body.appendChild(node);
  render(html`<${Modal} title=${title} onClose=${() => finish(null)} actions=${buttons(finish)}>${body(finish)}<//>`, node);
  return promise;
}

const text = message => html`<pre class="dlg-msg">${message}</pre>`;

// «Да/нет»: главная кнопка — `ok` (по умолчанию «Подтвердить»), `danger` — опасное действие; отмена (Esc, затемнение) → false.
export function dialogConfirm(message, { title = 'Подтвердите действие', ok = 'Подтвердить', cancel = 'Отмена', danger = false } = {}) {
  return show({
    title, body: () => text(message),
    buttons: finish => html`<button class="btn" onClick=${() => finish(false)}>${cancel}</button>
      <button class=${'btn' + (danger ? ' danger' : '')} data-default onClick=${() => finish(true)}>${ok}</button>`,
  });
}

// Сообщение: одна кнопка «Закрыть» (Esc и затемнение — тоже).
export function dialogAlert(message, { title = 'Внимание', ok = 'Закрыть' } = {}) {
  return show({
    title, body: () => text(message),
    buttons: finish => html`<button class="btn" data-default onClick=${() => finish(true)}>${ok}</button>`,
  });
}

// Вопрос с полем: фокус в поле (его даёт общий Modal), Enter отправляет; отмена (Esc, затемнение, «Отмена») → null.
export function dialogPrompt(title, value = '', { ok = 'ОК', cancel = 'Отмена' } = {}) {
  const id = 'dlg-in-' + (++seq);
  const promise = show({
    title,
    body: finish => html`<input id=${id} class="field dlg-in" defaultValue=${value}
      onKeyDown=${e => { if (e.key === 'Enter') { e.preventDefault(); finish(e.target.value); } }} />`,
    buttons: finish => html`<button class="btn" onClick=${() => finish(null)}>${cancel}</button>
      <button class="btn" data-default onClick=${() => finish((document.getElementById(id) || {}).value)}>${ok}</button>`,
  });
  return promise;
}
