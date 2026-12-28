// Раздел «Внимание» (главная): что ждёт вас прямо сейчас.
import { useEffect } from 'preact/hooks';
import { useState } from 'preact/hooks';
import { html, usePoll, navigate, enc, fmtIdle, statusClass, parseHash, useRoute } from '/ui/kit.js';
import { AskRow } from '/ui/asks.js';

const at = t => t ? new Date(t * 1000).toLocaleString('ru-RU', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }) : '';

function Row({ i }) {
  return html`<div class="it" onClick=${() => navigate('/sessions', { s: '2h', a: enc(i.name), m: '' })}>
    <span class=${'dot ' + statusClass(i.status)}></span><span class="nm">${i.mark || ''} ${i.name}</span>
    ${i.unread ? html`<span class="ub badge">✉ ${i.unread}</span>` : null}<small>${i.group}${i.idle != null ? ' · ' + fmtIdle(i.idle) : ''}</small>
    ${i.remote && !i.term ? null : html`<a class="k" href=${'#/sessions?s=1&o=' + enc(i.name)} onClick=${e => { e.stopPropagation(); navigate('/sessions', { s: '1', o: enc(i.name), m: '' }); e.preventDefault(); }}>терминал</a>`}</div>`;
}

export function Attention({ onClose }) {
  const d = usePoll('/api/attention', 4000, null);
  const route = useRoute();
  const [tick, setTick] = useState(0);                       // after an answer: ask again at once
  const aq = usePoll('/api/asks?n=' + tick, 5000, null);
  const asks = aq && aq.available ? aq.asks : [];            // no `ask` in aimost: the section is not drawn
  const open = route.params.q || '';                         // the opened question is in the address (`q=<id>`)
  const toggle = q => navigate(route.path, { ...route.params, q: open === q ? '' : q });
  useEffect(() => { const f = e => e.key === 'Escape' && onClose(); addEventListener('keydown', f); return () => removeEventListener('keydown', f); }, []);
  const body = !d ? html`<div class="dim">загрузка…</div>` : html`<div>
    ${asks.length ? html`<h3>❓ Вопросы агентов <small class="dim">${asks.length}</small></h3>
      <div class="list">${asks.map(a => html`<${AskRow} a=${a} open=${open === a.q} onToggle=${() => toggle(a.q)} onDone=${() => setTick(tick + 1)} />`)}</div>` : null}
    ${d.problems && d.problems.length ? html`<h3>⚠ Готовность ролей <small class="dim">${d.problems.length}</small></h3>
      <div class="feed">${d.problems.map(p => html`<div class="ev"><b>${p.name}</b>${p.lines.map(l => html`<div class="bad">${l}</div>`)}</div>`)}</div>` : null}
    <h3>✋ Ждут вас <small class="dim">${d.waiting.length}</small></h3>
    <div class="list">${d.waiting.map(i => html`<${Row} i=${i} />`)}${!d.waiting.length && html`<div class="dim">никто не ждёт</div>`}</div>
    <h3>✉ Непрочитанное в ящиках <small class="dim">${d.unread.length}</small></h3>
    <div class="list">${d.unread.map(i => html`<${Row} i=${i} />`)}${!d.unread.length && html`<div class="dim">всё прочитано</div>`}</div>
    ${d.limits && d.limits.length ? html`<h3>Лимиты: сбой источника <small class="dim">${d.limits.length}</small></h3>
      <div class="feed">${d.limits.map(l => html`<div class="ev"><span class="dim">${at(l.error_since)}</span> <b>${l.alias}</b> <span class="bad">${l.error}</span> <small class="dim">×${l.error_count}${l.last_ok ? ' · последний успех ' + at(l.last_ok) : ''}</small></div>`)}</div>` : null}
    <h3>Уведомления рабочего стола</h3>
    <div class="feed">${d.notifications.map(n => html`<div class="ev"><span class="dim">${at(n.t)}</span> <b>${n.title}</b> <small class="dim">${n.app}${n.count > 1 ? ' ×' + n.count : ''}</small><div>${n.body}</div></div>`)}
      ${!d.notifications.length && html`<div class="dim">уведомлений нет</div>`}</div></div>`;
  return html`<div class="modal-bg" onMouseDown=${e => e.target === e.currentTarget && onClose()}><div class="modal" role="dialog" aria-label="Внимание">
    <div class="modal-h"><b>✋ Внимание</b>${d ? html`<small class="dim">всего агентов: ${d.total}</small>` : null}<span class="x" title="закрыть (Esc)" onClick=${onClose}>✕</span></div>
    <div class="modal-b">${body}</div></div></div>`;
}
