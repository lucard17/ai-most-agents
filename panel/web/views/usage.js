// Раздел «Расходы»: готовый дашборд aia (ai-most-agents) внутри панели — его не дублируем, он и есть источник цифр.
// Сверху — блок DeepSeek (баланс и расход за 24 ч двумя способами), только если ключ настроен.
import { html, usePoll, useRoute, navigate } from '/ui/kit.js';
import { Lines } from '/ui/chart.js';
import { ModelSpend } from '/ui/models.js';

const usd = v => v == null ? '—' : '$' + v.toFixed(v < 1 ? 3 : 2);

export function DeepSeek() {
  const d = usePoll('/api/deepseek', 60000, null);
  if (!d || !d.configured) return null;
  const s = d.samples || [];
  const diff = d.spent_24h_balance != null && d.spent_24h_counted != null ? d.spent_24h_balance - d.spent_24h_counted : null;
  return html`<div class="cards" style="margin:10px 14px 0">
    <div class="card"><b>DeepSeek: баланс</b><div style="font-size:20px">${usd(d.balance_usd)}</div>
      <div class="dim">${d.balance_usd == null ? 'замера пока нет' : 'замер раз в 10 минут'}</div></div>
    <div class="card"><b>Потрачено за 24 ч</b><div>по балансу: ${usd(d.spent_24h_balance)}</div><div>по нашему счёту: ${usd(d.spent_24h_counted)}</div>
      ${diff != null ? html`<div class="dim">разница ${diff >= 0 ? '+' : '−'}${usd(Math.abs(diff))}</div>` : null}
      <div class="dim" title="Баланс DeepSeek отдаёт с задержкой, а пополнение в расход не входит: цифры сходятся не сразу.">баланс приходит с задержкой; пополнения не считаются</div></div>
    ${s.length > 1 ? html`<div class="card"><b>Баланс за 24 ч</b><${Lines} xs=${s.map(p => p[0])} lines=${[{ label: 'баланс', color: '#6a8ad0', ys: s.map(p => p[1]) }]} yfmt=${v => '$' + v.toFixed(2)} height=${70} /></div>` : null}
  </div>`;
}

// Все роли вместе по моделям: /api/models (база расхода aia, только чтение, кэш 60 с); период — в адресе (#/usage?d=N).
export function Models() {
  const r = useRoute(), q = +(r.params && r.params.d), days = [1, 3, 7, 14].includes(q) ? q : 3;
  const setDays = n => navigate('/usage', { d: n });
  const d = usePoll(`/api/models?days=${days}`, 60000, null);
  return html`<div style="margin:10px 14px 0"><div class="seg">${[1, 3, 7, 14].map(n => html`<span class=${'chip' + (n === days ? ' on' : '')} onClick=${() => setDays(n)}>${n} д</span>`)}</div>
    ${d && d.by_model ? html`<${ModelSpend} byModel=${d.by_model} series=${d.series_by_model} days=${days} />` : html`<div class="dim">загрузка…</div>`}</div>`;
}

export function Usage() {
  return html`<div style="flex:1;display:flex;flex-direction:column;min-width:0;min-height:0;overflow:auto"><${DeepSeek} /><${Models} />
    <iframe class="term" style="min-height:70vh" src="http://usage.localhost/" title="Расход агентов (aia dashboard)"></iframe></div>`;
}
