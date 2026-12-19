// Раздел «Расходы»: провайдеры и подписки (лимиты aia limits + расход из usage.db за период), блок DeepSeek
// (баланс и расход за 24 ч), расход по моделям и готовый дашборд aia в рамке. Период — в адресе (#/usage?d=N).
import { html, usePoll, navigate } from '/ui/kit.js';
import { Lines, fmtTok } from '/ui/chart.js';
import { ModelSpend } from '/ui/models.js';
import { LimitRow } from '/ui/limits.js';

const usd = v => v == null ? '—' : '$' + v.toFixed(v < 1 ? 3 : 2);
const DAYS = [1, 3, 7, 14, 30];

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

// Подписки и провайдеры одной строкой на алиас: лимиты из /api/limits, расход из /api/usage-providers (за период).
// Провайдер без лимитов (нет рецепта/лаунчера) и подписка без ответов в периоде показываются каждая своей карточкой.
function byAlias(lims, spend) {
  const lim = {}, used = new Set(), out = [];
  for (const r of (lims && lims.subscriptions) || []) lim[r.alias] = r;
  for (const p of (spend && spend.providers) || []) { used.add(p.provider); out.push({ alias: p.provider, p, lim: lim[p.provider] || null }); }
  for (const r of (lims && lims.subscriptions) || []) if (!used.has(r.alias)) { used.add(r.alias); out.push({ alias: r.alias, p: null, lim: r }); }
  return out;
}

function ProviderCard({ x, days }) {
  const { alias, p, lim: l } = x;
  const fam = (p && p.family) || (l && l.family) || '';
  const models = (p && p.models) || [];
  return html`<div class="card pv-card">
    <div class="pv-head"><b class="pv-alias">${alias}</b>${fam && fam !== alias ? html`<span class="tag">${fam}</span>` : null}
      ${p ? html`<span class="lp" title="доля взвешенных токенов всех провайдеров за период">${p.share_pct.toFixed(1)}%</span>` : null}</div>
    ${l ? html`<${LimitRow} r=${l} name=${false} />` : html`<div class="dim">лимитов нет: подписка не из aia limits</div>`}
    ${p ? html`<div class="pv-use">
      <div>${p.requests} отв.${p.subagent_requests ? ' · +' + p.subagent_requests + ' суб-агентов' : ''} · ${p.sessions} сесс.${'cost_usd' in p ? ' · ' + usd(p.cost_usd) : ''}</div>
      <div class="dim">токены: вход ${fmtTok(p.tokens.input)} · выход ${fmtTok(p.tokens.output)} · кэш ↺ ${fmtTok(p.tokens.cache_read)} · запись ${fmtTok(p.tokens.cache_write_1h + p.tokens.cache_write_5m)}</div>
      ${models.length ? html`<div class="pv-models">${models.slice(0, 6).map(m => html`<span class="lp" title=${m.requests + ' ответов'}>${m.model} · ${m.requests}</span>`)}${models.length > 6 ? html`<span class="dim">+ ещё ${models.length - 6}</span>` : null}</div>` : null}
    </div>` : html`<div class="dim">за ${days} д ответов нет</div>`}
  </div>`;
}

export function Providers({ days }) {
  const spend = usePoll(`/api/usage-providers?days=${days}`, 60000, null);
  const lims = usePoll('/api/limits', 60000, null);
  if (!spend && !lims) return html`<div class="dim" style="margin:10px 14px 0">загрузка…</div>`;
  const fams = (spend && spend.families) || [], tot = (spend && spend.total) || null, rows = byAlias(lims, spend);
  return html`<h3 style="margin:14px 14px 0">Провайдеры и подписки <small class="dim">лимиты подписок (aia limits) и расход за ${days} д по базе aia usage</small></h3>
    ${fams.length ? html`<div class="pv-fams" style="margin:6px 14px 0">${fams.map(f => html`<span class="lp" title=${'провайдеры: ' + f.providers.join(', ')}>${f.family} ${f.share_pct.toFixed(1)}%${'cost_usd' in f ? ' · ' + usd(f.cost_usd) : ''}</span>`)}${tot && tot.requests ? html`<span class="dim">всего ${tot.requests} отв.${tot.subagent_requests ? ' (+' + tot.subagent_requests + ' суб-агентов)' : ''}${tot.cost_usd != null ? ' · ' + usd(tot.cost_usd) : ''}</span>` : null}</div>` : null}
    <div class="cards pv-grid">${rows.map(x => html`<${ProviderCard} key=${x.alias} x=${x} days=${days} />`)}</div>
    ${!rows.length ? html`<div class="dim" style="margin:8px 14px 0">данных нет: подписок в конфиге нет, база расхода не читается</div>` : null}
    ${spend && !spend.error && tot && !tot.requests ? html`<div class="dim" style="margin:6px 14px 0">за ${days} д ответов не было</div>` : null}`;
}

// Все роли вместе по моделям: /api/models (база расхода aia, только чтение, кэш 60 с); период — общий из адреса.
export function Models({ days }) {
  const d = usePoll(`/api/models?days=${days}`, 60000, null);
  return d && d.by_model ? html`<${ModelSpend} byModel=${d.by_model} series=${d.series_by_model} days=${days} />` : html`<div class="dim">загрузка…</div>`;
}

export function Usage({ route }) {
  const q = +(route && route.params && route.params.d), days = DAYS.includes(q) ? q : 3;
  const setDays = n => navigate('/usage', { d: n });
  return html`<div style="flex:1;display:flex;flex-direction:column;min-width:0;min-height:0;overflow:auto">
    <div class="seg" style="margin:10px 14px 0">${DAYS.map(n => html`<span class=${'chip' + (n === days ? ' on' : '')} onClick=${() => setDays(n)}>${n} д</span>`)}</div>
    <${Providers} days=${days} />
    <${DeepSeek} />
    <div style="margin:10px 14px 0"><${Models} days=${days} /></div>
    <iframe class="term" style="min-height:70vh" src="http://usage.localhost/" title="Расход агентов (aia dashboard)"></iframe></div>`;
}
