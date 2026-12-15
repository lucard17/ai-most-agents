// Расход по моделям: столбики с накоплением по дням или часам, постоянная легенда, таблица за период.
// Один цвет на имя модели везде (палитра + хеш имени); «other» — всегда серый. Вес — взвешенные токены (у каждой модели свои веса).
import { html } from '/ui/kit.js';
import { useState } from 'preact/hooks';
import { Bars, Legend, fmtTok } from '/ui/chart.js';

const PALETTE = ['#6a8ad0', '#e0933a', '#4ec07a', '#c586c0', '#d7ba4a', '#4fc1d0', '#e06c75', '#9bbf5a', '#b58ae0', '#d08a6a', '#5aa0a0', '#a0a0e0'];
export const modelColor = name => {
  if (name === 'other') return '#6b7280';
  let h = 0; for (const c of name) h = (h * 31 + c.charCodeAt(0)) >>> 0;
  return PALETTE[h % PALETTE.length];
};
const usd = v => '$' + v.toFixed(v < 1 ? 3 : 2);
const pct = (v, t) => t > 0 ? Math.round(v / t * 100) + '%' : '—';
const dayKey = t => { const d = new Date(t * 1000); return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime() / 1000; };

export function ModelSpend({ byModel, series, days }) {
  const [mode, setMode] = useState('');
  const hourOk = days <= 3;
  const m = hourOk ? (mode || 'hour') : 'day';
  const list = byModel || [];
  if (!list.length) return null;
  const names = list.map(x => x.model);
  const step = days <= 3 ? 3600 : 21600;
  let xs, cols;
  if (m === 'hour') {
    xs = (series || []).map(b => b.t + step / 2);
    cols = (series || []).map(b => b.models);
  } else {
    const by = new Map();
    for (const b of series || []) {
      const k = dayKey(b.t + step / 2), cell = by.get(k) || {};
      for (const [n, v] of Object.entries(b.models)) cell[n] = { eq: (cell[n] ? cell[n].eq : 0) + v.eq };
      by.set(k, cell);
    }
    const keys = [...by.keys()].sort((a, b) => a - b);
    xs = keys.map(k => k + 43200); cols = keys.map(k => by.get(k));
  }
  const bars = names.map(n => ({ label: n, color: modelColor(n), ys: cols.map(c => (c[n] ? Math.round(c[n].eq) : 0)) }));
  const usdTot = list.reduce((s, x) => s + (x.cost_usd || 0), 0);
  const eqTot = list.reduce((s, x) => s + (x.cost_usd == null ? x.eq : 0), 0);
  const legend = list.map(x => ({ color: modelColor(x.model), label: x.cost_usd != null
    ? `${x.model} · ${usd(x.cost_usd)} · ${pct(x.cost_usd, usdTot)}`
    : `${x.model} · ${fmtTok(Math.round(x.eq))} · ${pct(x.eq, eqTot)} лимита` }));
  return html`<h3>Расход по моделям <small class="dim">взвешенные токены, у каждой модели свои веса; доля — внутри своей группы (доллары у моделей с прайсом, лимит у остальных)</small></h3>
    <div class="seg">${hourOk ? html`<span class=${'chip' + (m === 'day' ? ' on' : '')} onClick=${() => setMode('day')}>по дням</span><span class=${'chip' + (m === 'hour' ? ' on' : '')} onClick=${() => setMode('hour')}>по часам</span>` : html`<span class="chip on">по дням</span>`}</div>
    <${Bars} xs=${xs} bars=${bars} step=${m === 'hour' ? step : 86400} />
    <${Legend} items=${legend} />
    <table class="tbl"><thead><tr><th>модель</th><th>ответов</th><th>вывод</th><th>кэш: чтение</th><th>вес</th><th>$</th></tr></thead><tbody>${list.map(x => html`<tr>
      <td style="text-align:left"><span class="lg"><i style=${'background:' + modelColor(x.model)}></i>${x.model}</span></td><td>${x.requests}</td><td>${fmtTok(x.tokens.output)}</td><td>${fmtTok(x.tokens.cache_read)}</td>
      <td>${fmtTok(Math.round(x.eq))}</td><td>${x.cost_usd != null ? usd(x.cost_usd) : ''}</td></tr>`)}</tbody></table>`;
}
