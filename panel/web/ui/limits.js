// Лимиты подписок (aia limits) — общие кирпичи для «Сессий» и «Расходов»: формат процента/сброса/денег и строка подписки.
// Окно >= 80% — жёлтым, >= 95% — красным; ошибка/неизвестный/устаревший источник — заметка на строке, не рушит остальные.
import { html } from '/ui/kit.js';

export const fmtPct = v => Number.isInteger(v) ? v + '%' : (Math.round(v * 10) / 10) + '%';
export const fmtReset = t => { if (!t) return '';
  const ms = t * 1000 - Date.now();
  if (ms <= 0) return 'сейчас';
  const d = Math.floor(ms / 86400000), h = Math.floor(ms % 86400000 / 3600000), m = Math.floor(ms % 3600000 / 60000);
  if (d) return d + 'd' + (h ? ' ' + h + 'h' : '');
  if (h) return h + 'h' + (m ? ' ' + m + 'm' : '');
  if (m) return m + 'm';
  return '<1m'; };
export const fmtAnchor = t => { if (!t) return ''; const d = new Date(t * 1000);
  return d.toLocaleDateString('ru-RU', { day: '2-digit', month: '2-digit', year: 'numeric' }) + ' '
    + d.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' }); };
export const fmtMoney = v => { const a = Math.abs(v || 0); return a >= 1 ? (v || 0).toFixed(2) : a >= 0.0001 ? (v || 0).toFixed(4) : (v || 0).toFixed(6); };
export const curSign = c => c === 'USD' ? '$' : c === 'RUB' ? '₽' : c === 'EUR' ? '€' : (c || '') + ' ';

export function LimitRow({ r, name = true }) {
  const ws = r.windows || [], bal = r.balances || [], sp = r.spend || null, cap = r.capacity || null;
  const tip = [r.family && r.family !== r.alias ? 'семейство ' + r.family : '', ...(r.notes || [])].filter(Boolean).join(' · ');
  const flags = html`${r.stale ? html`<span class="lp badge w" title="источник давно не обновлялся">устарело</span>` : null}
      ${r.status === 'error' ? html`<span class="lp badge c">ошибка</span>` : null}
      ${r.status === 'unknown' ? html`<span class="lp badge">нет данных</span>` : null}`;
  return html`<div class=${'lim-i' + (r.status === 'error' ? ' bad' : '')} title=${tip}>
    ${name ? html`<div class="lim-h"><b>${r.alias}</b>${r.family && r.family !== r.alias ? html` <span class="dim">${r.family}</span>` : null}${flags}</div>`
      : (r.stale || r.status !== 'ok') ? html`<div class="lim-h">${flags}</div>` : null}
    ${ws.length ? html`<div class="lim-w">${ws.map(w => html`<span class=${'lp badge' + (w.used_percent >= 80 ? (w.used_percent >= 95 ? ' c' : ' w') : '')} title=${w.key + ': ' + fmtPct(w.used_percent) + (w.resets_at ? ', сброс ' + new Date(w.resets_at * 1000).toLocaleString('ru-RU') : '')}>${w.key} ${fmtPct(w.used_percent)}${w.resets_at ? html`<small> ↺ ${fmtReset(w.resets_at)}</small>` : null}</span>`)}</div>` : null}
    ${(r.anchor || r.cost_usd_month) ? html`<div class="lim-b"><span class="dim" title="якорная дата подписки — от неё идёт отсчёт; цена подписки">${r.anchor ? 'отсчёт с ' + fmtAnchor(r.anchor) : ''}${r.anchor && r.cost_usd_month ? ' · ' : ''}${r.cost_usd_month ? 'подписка $' + r.cost_usd_month + '/мес' : ''}</span></div>` : null}
    ${bal.length ? html`<div class="lim-b">${bal.map(b => html`<span>${curSign(b.currency)}${fmtMoney(b.amount)}</span>`)}</div>` : null}
    ${sp ? html`<div class="lim-b" title=${'за месяц: ' + sp.month.requests + ' запр., ' + sp.month_errors + ' ошибок'}>сегодня ${sp.today.requests} запр. · ${curSign(sp.currency)}${fmtMoney(sp.today.amount)} · месяц ${curSign(sp.currency)}${fmtMoney(sp.month.amount)}</div>` : null}
    ${cap ? html`<div class="lim-b">слоты ${cap.used}/${cap.total}${cap.free ? ' · свободно ' + cap.free : ''}</div>` : null}
    ${r.status === 'error' ? html`<div class="lim-b bad">${r.error || 'ошибка'}${r.error_count > 1 ? ' ×' + r.error_count : ''}${r.last_ok ? html`<span class="dim"> · последний успех ${fmtAnchor(r.last_ok)}</span>` : null}</div>` : null}
    ${r.status === 'unknown' && (r.notes || []).length ? html`<div class="lim-b">${r.notes.join(' · ')}</div>` : null}</div>`;
}
