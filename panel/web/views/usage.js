// Раздел «Расходы»: провайдеры и подписки (лимиты aia limits + расход из usage.db за период), блок DeepSeek
// (баланс и расход за 24 ч), DeepSeek по подпискам (сравнение $ peak/off-peak и отдача 1% лимита), расход по
// моделям и готовый дашборд aia в рамке. Период — d=N, открытый провайдер — p=<алиас> в адресе (#/usage?d=N&p=go).
import { html, usePoll, navigate, Chev } from '/ui/kit.js';
import { Lines, fmtTok } from '/ui/chart.js';
import { ModelSpend } from '/ui/models.js';
import { LimitRow, fmtAnchor } from '/ui/limits.js';

const usd = v => v == null ? '—' : '$' + v.toFixed(v < 1 ? 3 : 2);
const limitPct = lp => { const ks = Object.keys(lp || {}); return ks.length ? ks.map(k => k + ' ' + Number(lp[k]).toFixed(1) + '%').join(' · ') : ''; };
const DAYS = [1, 3, 7, 14, 30];
const dayStr = t => new Date(t * 1000).toISOString().slice(0, 10);

export function DeepSeek() {
  const d = usePoll('/api/deepseek', 60000, null);
  if (!d || !d.configured) return null;
  const s = d.samples || [];
  const diff = d.spent_24h_balance != null && d.spent_24h_counted != null ? d.spent_24h_balance - d.spent_24h_counted : null;
  return html`<div class="cards" style="margin:10px 14px 0">
    <div class="card"><b>DeepSeek: баланс</b><div class="num">${usd(d.balance_usd)}</div>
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

// Детали подписки по клику на карточку: модели и дни, деньги peak / off-peak (/api/usage-provider).
function ProviderDetail({ alias, days }) {
  const d = usePoll(`/api/usage-provider?alias=${encodeURIComponent(alias)}&days=${days}`, 60000, null);
  if (!d) return html`<div class="dim" style="margin-top:6px">загрузка…</div>`;
  const models = d.models || [], rows = (d.by_day || []).slice().reverse();
  return html`<div class="pv-detail">
    ${'cost_usd' in d ? html`<div class="dim">peak: ${d.peak_requests + d.peak_subagent_requests} отв. · ${usd(d.peak_cost_usd)} · off-peak: ${d.offpeak_requests + d.offpeak_subagent_requests} отв. · ${usd(d.offpeak_cost_usd)}</div>` : null}
    ${models.length ? html`<table class="pv-tab"><thead><tr><th>модель</th><th>отв.</th><th>суб</th><th>$</th><th>peak $</th><th>off $</th></tr></thead><tbody>
      ${models.map(m => html`<tr><td>${m.model}</td><td>${m.requests}</td><td>${m.subagent_requests}</td><td>${'cost_usd' in m ? usd(m.cost_usd) : '—'}</td><td>${'cost_usd' in m ? usd(m.peak_cost_usd) : '—'}</td><td>${'cost_usd' in m ? usd(m.offpeak_cost_usd) : '—'}</td></tr>`)}
    </tbody></table>` : html`<div class="dim">моделей нет</div>`}
    ${rows.length ? html`<table class="pv-tab"><thead><tr><th>день (UTC)</th><th>отв.</th><th>суб</th><th>сесс.</th><th>$</th></tr></thead><tbody>
      ${rows.map(r => html`<tr><td>${dayStr(r.day)}</td><td>${r.requests}</td><td>${r.subagent_requests}</td><td>${r.sessions}</td><td>${'cost_usd' in r ? usd(r.cost_usd) : '—'}</td></tr>`)}
    </tbody></table>` : null}
  </div>`;
}

function ProviderCard({ x, days, open, onToggle }) {
  const { alias, p, lim: l } = x;
  const fam = (p && p.family) || (l && l.family) || '';
  const models = (p && p.models) || [];
  return html`<div class="card pv-card">
    <div class="pv-head pv-click" title="подробнее: модели, дни, peak / off-peak" onClick=${onToggle}><${Chev} open=${open} /><b class="pv-alias">${alias}</b>${fam && fam !== alias ? html`<span class="tag badge">${fam}</span>` : null}
      ${p ? html`<span class="lp badge" title="доля взвешенных токенов всех провайдеров за период">${p.share_pct.toFixed(1)}%</span>` : null}</div>
    ${l ? html`<${LimitRow} r=${l} name=${false} />` : html`<div class="dim">лимитов нет: подписка не из aia limits</div>`}
    ${p ? html`<div class="pv-use">
      <div>${p.requests} отв.${p.subagent_requests ? ' · +' + p.subagent_requests + ' суб-агентов' : ''} · ${p.sessions} сесс.${'cost_usd' in p ? ' · ' + usd(p.cost_usd) : ''}</div>
      <div class="dim">токены: вход ${fmtTok(p.tokens.input)} · выход ${fmtTok(p.tokens.output)} · кэш ↺ ${fmtTok(p.tokens.cache_read)} · запись ${fmtTok(p.tokens.cache_write_1h + p.tokens.cache_write_5m)}</div>
      ${models.length ? html`<div class="pv-models">${models.slice(0, 6).map(m => html`<span class="lp badge" title=${m.requests + ' ответов'}>${m.model} · ${m.requests}</span>`)}${models.length > 6 ? html`<span class="dim">+ ещё ${models.length - 6}</span>` : null}</div>` : null}
    </div>` : html`<div class="dim">за ${days} д ответов нет</div>`}
    ${open ? html`<${ProviderDetail} alias=${alias} days=${days} />` : null}
  </div>`;
}

export function Providers({ days, open, onToggle }) {
  const spend = usePoll(`/api/usage-providers?days=${days}`, 60000, null);
  const lims = usePoll('/api/limits', 60000, null);
  if (!spend && !lims) return html`<div class="dim" style="margin:10px 14px 0">загрузка…</div>`;
  const fams = (spend && spend.families) || [], tot = (spend && spend.total) || null, rows = byAlias(lims, spend);
  return html`<h3 style="margin:14px 14px 0">Провайдеры и подписки <small class="dim">лимиты подписок (aia limits) и расход за ${days} д по базе aia usage</small></h3>
    ${fams.length ? html`<div class="pv-fams" style="margin:6px 14px 0">${fams.map(f => html`<span class="lp badge" title=${'провайдеры: ' + f.providers.join(', ')}>${f.family} ${f.share_pct.toFixed(1)}%${'cost_usd' in f ? ' · ' + usd(f.cost_usd) : ''}</span>`)}${tot && tot.requests ? html`<span class="dim">всего ${tot.requests} отв.${tot.subagent_requests ? ' (+' + tot.subagent_requests + ' суб-агентов)' : ''}${tot.cost_usd != null ? ' · ' + usd(tot.cost_usd) : ''}</span>` : null}</div>` : null}
    <div class="cards pv-grid">${rows.map(x => html`<${ProviderCard} key=${x.alias} x=${x} days=${days} open=${open === x.alias} onToggle=${() => onToggle(x.alias)} />`)}</div>
    ${!rows.length ? html`<div class="dim" style="margin:8px 14px 0">данных нет: подписок в конфиге нет, база расхода не читается</div>` : null}
    ${spend && !spend.error && tot && !tot.requests ? html`<div class="dim" style="margin:6px 14px 0">за ${days} д ответов не было</div>` : null}`;
}

// DeepSeek по подпискам: сравнение по фактической модели ответа (usage.model_providers) — ответы, токены, $ по прайсу
// DeepSeek с peak / off-peak, и отдача 1% окна лимита (снимки aia limits против токенов/$ за те же интервалы).
function Compare({ days }) {
  const d = usePoll(`/api/usage-compare?days=${days}`, 60000, null);
  if (!d) return html`<div class="dim" style="margin:12px 14px 0">загрузка…</div>`;
  const provs = d.providers || [], lims = d.limits || [], an = d.anchors || {};
  const anNames = Object.keys(an);
  if (!provs.length && !lims.length) return null;
  return html`<h3 style="margin:16px 14px 0">DeepSeek по подпискам <small class="dim">$ — по прайсу DeepSeek (peak ×1, off-peak ×0.5), по фактической модели ответа</small></h3>
    ${anNames.length ? html`<div class="dim" style="margin:4px 14px 0">подписочный месяц от якорной даты: ${anNames.map(k => k + ' с ' + fmtAnchor(an[k])).join(' · ')}</div>` : null}
    ${provs.length ? html`<div class="pv-scroll"><table class="pv-tab">
      <thead><tr><th>подписка</th><th>модель</th><th>ответов</th><th>суб</th><th>токены</th><th>$</th><th>peak $</th><th>off-peak $</th><th>$/отв.</th><th>$/1k ток.</th><th>peak/off</th></tr></thead>
      <tbody>${provs.flatMap(p => (p.models || []).map(m => {
        const all = m.requests + m.subagent_requests;
        const pk = m.peak.requests + m.peak.subagent_requests, off = m.offpeak.requests + m.offpeak.subagent_requests;
        const toks = Object.values(m.tokens).reduce((a, b) => a + b, 0);
        return html`<tr><td><b>${p.provider}</b></td><td>${m.model}</td><td>${all}</td><td>${m.subagent_requests}</td><td>${fmtTok(toks)}</td><td>${usd(m.cost_usd)}</td><td>${usd(m.peak.cost_usd)}</td><td>${usd(m.offpeak.cost_usd)}</td><td>$${m.cost_per_request.toFixed(5)}</td><td>$${m.cost_per_1k_tokens.toFixed(5)}</td><td>${all ? Math.round(100 * pk / all) + '% / ' + Math.round(100 * off / all) + '%' : '—'}</td></tr>`;
      }))}</tbody>
    </table></div>` : null}
    ${lims.length ? html`<div class="dim" style="margin:10px 14px 0">Отдача лимита по снимкам aia limits: токены подписки и $ на 1% окна (между изменением процента и следующим, без сброса) и оценка на 100% окна</div>
      <div class="pv-scroll"><table class="pv-tab">
        <thead><tr><th>подписка</th><th>окно</th><th>сейчас</th><th>пар</th><th>токенов/1%</th><th>$/1%</th><th>100% токенов</th><th>100% $</th><th>отдача $/$</th><th>r</th></tr></thead>
        <tbody>${lims.flatMap(a => {
          const lat = Object.fromEntries((a.latest || []).map(w => [w.key, w]));
          return (a.windows || []).map(w => html`<tr><td><b>${a.alias}</b>${a.cost_usd_month ? html` <span class="dim" title="цена подписки">$${a.cost_usd_month}/мес</span>` : null}</td><td>${w.key}</td><td>${lat[w.key] ? lat[w.key].used_percent + '%' : '—'}</td><td>${w.pairs}</td><td>${w.tokens_per_pct != null ? fmtTok(Math.round(w.tokens_per_pct)) : '—'}</td><td>${w.usd_per_pct != null ? '$' + w.usd_per_pct.toFixed(4) : '—'}</td><td>${w.estimated_window_tokens != null ? fmtTok(Math.round(w.estimated_window_tokens)) : '—'}</td><td>${w.estimated_window_usd != null ? usd(w.estimated_window_usd) : '—'}</td><td>${w.value_multiple != null ? w.value_multiple.toFixed(1) + '×' : '—'}</td><td>${w.r != null ? w.r.toFixed(2) : '—'}</td></tr>`);
        })}</tbody>
      </table></div>` : null}`;
}

// Все роли вместе по моделям: /api/models (база расхода aia, только чтение, кэш 60 с); период — общий из адреса.
export function Models({ days }) {
  const d = usePoll(`/api/models?days=${days}`, 60000, null);
  return d && d.by_model ? html`<${ModelSpend} byModel=${d.by_model} series=${d.series_by_model} days=${days} />` : html`<div class="dim">загрузка…</div>`;
}

// Роли за период: те же числа, что `aia usage report` — по подпискам $ (модели с ценой) и % от лимита подписки
// (доля роли в окнах лимита по снимкам aia limits /api/usage-roles).
function Roles({ days }) {
  const d = usePoll(`/api/usage-roles?days=${days}`, 60000, null);
  const roles = (d && d.roles) || [];
  if (!roles.length) return null;
  const rows = roles.flatMap(r => {
    const ps = r.providers || [];
    return ps.length ? ps.map((p, i) => ({ r, p, first: i === 0 })) : [{ r, p: null, first: true }];
  });
  return html`<h3 style="margin:14px 14px 0">Роли за ${days} д <small class="dim">$ по прайсу и оценка % от лимита подписки — как в aia usage report</small></h3>
    <div class="pv-scroll"><table class="pv-tab">
      <thead><tr><th>роль</th><th>подписка</th><th>отв.</th><th>$</th><th>% подписки</th></tr></thead>
      <tbody>${rows.map(x => html`<tr>
        <td>${x.first ? html`<b>${x.r.role}</b>` : html`<span class="dim">${x.r.role}</span>`}</td>
        <td>${x.p ? x.p.provider : '—'}</td>
        <td>${x.p ? x.p.requests + (x.p.subagent_requests ? ' (+' + x.p.subagent_requests + ')' : '') : '—'}</td>
        <td>${x.p && 'cost_usd' in x.p ? usd(x.p.cost_usd) : '—'}</td>
        <td title="доля роли в лимите подписки: used_percent × токены роли в окне / токены подписки">${x.p ? (limitPct(x.p.limit_pct) || '—') : '—'}</td>
      </tr>`)}</tbody>
    </table></div>`;
}

export function Usage({ route }) {
  const q = +(route && route.params && route.params.d), days = DAYS.includes(q) ? q : 3;
  const open = (route && route.params && route.params.p) || '';
  const setDays = n => navigate('/usage', { d: n, p: open });
  const toggle = a => navigate('/usage', { d: days, p: open === a ? '' : a });
  return html`<div style="flex:1;display:flex;flex-direction:column;min-width:0;min-height:0;overflow:auto">
    <div class="seg" style="margin:10px 14px 0">${DAYS.map(n => html`<span class=${'chip' + (n === days ? ' on' : '')} onClick=${() => setDays(n)}>${n} д</span>`)}</div>
    <${Providers} days=${days} open=${open} onToggle=${toggle} />
    <${Roles} days=${days} />
    <${Compare} days=${days} />
    <${DeepSeek} />
    <div style="margin:10px 14px 0"><${Models} days=${days} /></div>
    <iframe class="term" style="min-height:70vh" src="http://usage.localhost/" title="Расход агентов (aia dashboard)"></iframe></div>`;
}
