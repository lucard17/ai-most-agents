// Questions of agents to the owner (ai-most's registry): a row per open question and the answer controls.
// Answer from the panel only for a question without a card in chat (`answerable`); with a card — a link to the chat.
import { useState } from 'preact/hooks';
import { html, post, fmtIdle } from '/ui/kit.js';

const ago = at => at ? fmtIdle(Math.max(0, Math.round((Date.now() - at) / 1000))) + ' назад' : '';
const PLACE = { chat: 'в чате', terminal: 'в терминале', local: 'локально' };

export const resultLine = r => !r ? '' : r.result === 'accepted' ? 'принято' + (r.answer ? ': ' + (typeof r.answer === 'string' ? r.answer : Object.values(r.answer).join('; ')) : '')
  : r.result === 'already' ? 'уже: ' + (r.where || '?') + (r.by ? ' by ' + r.by : '') + ': ' + (r.answer ? (typeof r.answer === 'string' ? r.answer : Object.values(r.answer).join('; ')) : '')
  : 'отказано: ' + (r.why || r.error || '?');

function Part({ a, n, part, send, busy }) {
  const [text, setText] = useState('');
  const opts = part.options || [];
  return html`<div class="askpart">
    ${part.title ? html`<b>${part.title}</b>` : null}${part.text ? html`<div class="dim">${part.text}</div>` : null}
    <div class="row">${opts.map((o, k) => html`<button disabled=${busy} title=${part.recommended === o ? 'рекомендуемый' : ''} onClick=${() => send({ part: n, option: k + 1 })}>${k + 1}. ${o}</button>`)}</div>
    <div class="row"><input type="text" value=${text} placeholder=${part.multi ? 'номера вариантов: 1,3' : 'свой ответ'} onInput=${e => setText(e.target.value)} />
      <button disabled=${busy || !text.trim()} onClick=${() => send({ part: n, text: text.trim() }, () => setText(''))}>ответить</button></div></div>`;
}

export function AskControls({ a, onDone }) {
  const [busy, setBusy] = useState(false);
  const [res, setRes] = useState(null);
  if (!a.answerable) return html`<div class="asknote">вопрос с карточкой в чате — ответить там${a.link ? html`: <a href=${a.link} target="_blank" rel="noopener">открыть карточку</a>` : ''}</div>`;
  const parts = a.spec && a.spec.parts && a.spec.parts.length ? a.spec.parts : [{}];
  const send = async (body, ok) => {
    setBusy(true);
    try {
      const r = await post('/api/ask/answer', { q: a.q, ...body });
      const j = await r.json();
      setRes(j); if (j.result === 'accepted') { if (ok) ok(); if (onDone) onDone(); }
    } catch { setRes({ result: 'refused', why: 'ошибка запроса к панели' }); } finally { setBusy(false); }
  };
  return html`<div class="askctl">
    ${a.asked === 'terminal' && !a.where ? html`<div class="asknote">открыт в терминале сессии ${a.role} — ответ здесь тоже примется, если ai-most разрешит</div>` : null}
    ${parts.map((p, k) => html`<${Part} a=${a} n=${k + 1} part=${p} send=${send} busy=${busy} />`)}
    ${res ? html`<div class=${'askres' + (res.result === 'accepted' ? '' : ' bad')}>${resultLine(res)}${res.link ? html` <a href=${res.link} target="_blank" rel="noopener">карточка</a>` : null}</div>` : null}</div>`;
}

// One row; `open` shows the detail (the address keeps it: `q=<id>`), a click on the title toggles it.
export function AskRow({ a, open, onToggle, onDone }) {
  return html`<div class=${'it ask' + (open ? ' open' : '')} data-q=${a.q}>
    <div class="asktop" onClick=${onToggle}><span class="nm">❓ ${a.role}</span><span class="asktitle">${a.title}</span>
      <small class="dim">${PLACE[a.asked] || a.asked} · ${ago(a.at)}${a.mirror ? ' · зеркало: ' + a.mirror : ''}${a.post ? ' · карточка в чате' : ''}</small></div>
    ${open ? html`<${AskControls} a=${a} onDone=${onDone} />` : null}</div>`;
}
