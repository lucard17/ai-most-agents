// Раздел «Расходы»: провайдеры и подписки (лимиты aia limits + расход из usage.db за период, $ выходных токенов и
// живые сессии на провайдере) — СТРОКА на провайдера, по умолчанию свёрнута (имя, семья, доля, окна %, ответы, $,
// сессии); клик разворачивает подробности (модели, дни, peak / off-peak) и не сворачивает другие строки — открытые
// перечислены в адресе `p=<алиас>,<алиас>`; сортировка (`so=` в адресе: spend по расходу, alias по имени, week по
// недельному окну, requests по ответам, manual — вручную перетаскиванием, порядок в localStorage `ui.provOrder`).
// Затем блок DeepSeek (баланс и расход за 24 ч), блок прокси-failover (/api/proxy: состояния go-аккаунтов, ключ
// запасного, расход fallback за сегодня и потолок), расход по моделям, дашборд aia в рамке и в самом низу — роли
// (агенты) за период.
import { html, usePoll, navigate, useLocal, Chev } from '/ui/kit.js';
import { useState } from 'preact/hooks';
import { Lines, fmtTok } from '/ui/chart.js';
import { ModelSpend } from '/ui/models.js';
import { LimitRow, fmtPct } from '/ui/limits.js';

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

// Прокси-failover: то же, что `aia proxy status --json`. Аккаунты go-* — состояние (основной / запасной (открыт) /
// проба), сбои в окне и сколько открыт; запасной — ключ found/missing, расход за сегодня (UTC) против потолка, пауза.
const PX_STATE = { closed: 'основной', open: 'запасной (открыт)', half: 'проба' };
export function Proxy() {
  const d = usePoll('/api/proxy', 30000, null);
  if (!d) return null;
  if (!d.running) return d.enabled ? html`<div class="dim" style="margin:10px 14px 0">прокси-failover не запущен (${d.listen || '—'})</div>` : null;
  const ps = Object.entries(d.providers || {});
  return html`<h3 style="margin:14px 14px 0">Прокси-failover <small class="dim">${d.listen} · запасной ${d.fallback || '—'}: ${d.key === 'found' ? 'ключ есть' : 'ключа нет'}</small></h3>
    <div class="cards" style="margin:6px 14px 0">
      <div class="card"><b>Запасной расход за сегодня (UTC)</b><div class="num">${usd(d.today_usd)}</div>
        <div class="dim">${d.daily_usd ? 'потолок ' + usd(d.daily_usd) + (d.paused ? ' — пауза' : '') : 'потолок не задан'}</div></div>
      ${ps.map(([name, v]) => html`<div class="card"><b>${name}</b>
        <div>${PX_STATE[v.state] || v.state}${v.fails_in_window ? ' · сбоев в окне: ' + v.fails_in_window : ''}</div>
        ${v.open_for ? html`<div class="dim">открыт ${v.open_for} с</div>` : null}</div>`)}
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

// Порядок строк: по расходу (по умолчанию), по имени, по недельному окну, по ответам или вручную (перетаскивание).
const SORTS = [['spend', 'по расходу'], ['alias', 'по имени'], ['week', 'по неделе'], ['requests', 'по ответам'], ['manual', 'вручную']];
const weekPct = x => { const w = ((x.lim && x.lim.windows) || []).find(w => w.key === 'week'); return w ? w.used_percent : -1; };
function sortRows(rows, sort, order) {
  const by = {
    spend: (a, b) => ((b.p && b.p.cost_usd) || 0) - ((a.p && a.p.cost_usd) || 0) || a.alias.localeCompare(b.alias),
    alias: (a, b) => a.alias.localeCompare(b.alias),
    week: (a, b) => weekPct(b) - weekPct(a) || a.alias.localeCompare(b.alias),
    requests: (a, b) => ((b.p && b.p.requests) || 0) - ((a.p && a.p.requests) || 0) || a.alias.localeCompare(b.alias),
    manual: (a, b) => { const ia = order.indexOf(a.alias), ib = order.indexOf(b.alias); return (ia < 0 ? 1e9 : ia) - (ib < 0 ? 1e9 : ib) || a.alias.localeCompare(b.alias); },
  };
  return rows.slice().sort(by[sort] || by.spend);
}

// Строка подписки: свёрнута по умолчанию — имя, семья, доля, окна %, ответы, $, сессии; клик разворачивает подробности
// (лимиты, токены, модели, живые сессии, модели и дни peak / off-peak). Строки раскрываются независимо друг от друга.
// Грип ⋮⋮ тянет строку на другое место — порядок становится ручным.
// Окна лимитов в свёрнутой строке — колонками таблицы: процент и время сброса рядом, без наведения.
// Над списком — подписи колонок (.pv-cols): та же сетка, что у строки (.pv-head).
const WIN_COLS = ['5h', 'week', 'month'];
const COLS = ['', 'подписка', 'семья', 'доля', '5h', 'week', 'month', 'другие окна', 'ответы · $', 'сессии'];
const ProviderCols = () => html`<div class="pv-cols" aria-hidden="true">${COLS.map((c, i) => html`<span class=${i === 8 ? 'pv-sum' : ''}>${c}</span>`)}</div>`;
const fmtReset = ts => {
  const d = new Date(ts * 1000), now = new Date();
  const hm = d.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' });
  return (d - now) < 864e5 && d.getDate() === now.getDate() ? hm : d.toLocaleDateString('ru-RU', { day: '2-digit', month: '2-digit' }) + ' ' + hm;
};
const winCell = w => w ? html`<span class=${'lp badge' + (w.used_percent >= 80 ? (w.used_percent >= 95 ? ' c' : ' w') : '')}
    title=${w.key + ': ' + fmtPct(w.used_percent) + (w.resets_at ? ', сброс ' + new Date(w.resets_at * 1000).toLocaleString('ru-RU') : '')}>${w.key} ${fmtPct(w.used_percent)}</span>${w.resets_at ? html`<span class="pv-reset dim">↺ ${fmtReset(w.resets_at)}</span>` : null}` : null;

function ProviderRow({ x, days, open, onToggle, sessions, dragName, onDragStart, onDragEnd, onDragOver, onDrop }) {
  const { alias, p, lim: l } = x;
  const fam = (p && p.family) || (l && l.family) || '';
  const models = (p && p.models) || [];
  const on = sessions && sessions[alias];
  const ws = (l && l.windows) || [];
  return html`<div class=${'card pv-row' + (open ? ' open' : '') + (dragName === alias ? ' dragging' : '')}
      onDragOver=${e => { if (dragName && dragName !== alias) { e.preventDefault(); onDragOver(alias); } }}
      onDrop=${e => { e.preventDefault(); onDrop(alias); }}>
    <div class="pv-head pv-click" title="подробности — клик разворачивает / сворачивает" onClick=${onToggle}>
      <span class="pv-grip" draggable=${true} title="перетащить строку — ручной порядок (по умолчанию — порядок, каким разложили)"
        onClick=${e => e.stopPropagation()}
        onDragStart=${e => { e.stopPropagation(); try { e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', alias); } catch { } onDragStart(alias); }}
        onDragEnd=${onDragEnd}>⋮⋮</span>
      <span class="pv-name"><${Chev} open=${open} /><b class="pv-alias">${alias}</b></span>
      <span class="pv-c">${fam && fam !== alias ? html`<span class="tag badge">${fam}</span>` : null}</span>
      <span class="pv-c">${p ? html`<span class="lp badge" title="доля взвешенных токенов всех провайдеров за период">${p.share_pct.toFixed(1)}%</span>` : null}</span>
      ${WIN_COLS.map(k => html`<span class="pv-c pv-win">${winCell(ws.find(w => w.key === k))}</span>`)}
      <span class="pv-c">${ws.filter(w => !WIN_COLS.includes(w.key)).map(winCell)}${l && l.status === 'error' ? html`<span class="lp badge c" title=${l.error || 'ошибка'}>ошибка</span>` : null}${l && l.status === 'error' && l.stale ? html`<span class="lp badge w" title="последнее известное значение — источник сейчас не отвечает">устарело</span>` : null}</span>
      ${p ? html`<span class="pv-sum">${p.requests} отв.${p.subagent_requests ? ' (+' + p.subagent_requests + ' суб)' : ''}${'cost_usd' in p ? ' · ' + usd(p.cost_usd) : ''}${'output_cost_usd' in p ? ' · выход ' + usd(p.output_cost_usd) : ''}</span>` : html`<span class="pv-sum dim">за ${days} д ответов нет</span>`}
      <span class="dim pv-sessn" title="живых сессий на провайдере сейчас">${on ? on.length + ' сесс.' : ''}</span>
    </div>
    ${open ? html`<div class="pv-row-b">
      ${l ? html`<${LimitRow} r=${l} name=${false} />` : html`<div class="dim">лимитов нет: подписка не из aia limits</div>`}
      ${p ? html`<div class="pv-use">
        <div>${p.requests} отв.${p.subagent_requests ? ' · +' + p.subagent_requests + ' суб-агентов' : ''} · ${p.sessions} сесс.${'cost_usd' in p ? ' · ' + usd(p.cost_usd) : ''}</div>
        <div class="dim" title="вход и выход — токены ответов; выход $ — деньги выходных токенов всех ответов провайдера (с субагентами, peak / off-peak по прайсу)">токены: вход ${fmtTok(p.tokens.input)} · выход ${fmtTok(p.tokens.output)}${'output_cost_usd' in p ? ' (' + usd(p.output_cost_usd) + ')' : ''} · кэш ↺ ${fmtTok(p.tokens.cache_read)} · запись ${fmtTok(p.tokens.cache_write_1h + p.tokens.cache_write_5m)}</div>
        ${models.length ? html`<div class="pv-models">${models.slice(0, 6).map(m => html`<span class="lp badge" title=${m.requests + ' ответов'}>${m.model} · ${m.requests}</span>`)}${models.length > 6 ? html`<span class="dim">+ ещё ${models.length - 6}</span>` : null}</div>` : null}
      </div>` : null}
      ${on !== undefined ? html`<div class="pv-sess"><span class="dim">сейчас на провайдере:</span><span class="pv-sess-n">${on.length
        ? on.map(n => html`<a class="sc" href=${`#/sessions?s=2h&a=${encodeURIComponent(n)}`} title="открыть сессию">${n}</a>`)
        : html`<span class="dim">сессий нет</span>`}</span></div>` : null}
      <${ProviderDetail} alias=${alias} days=${days} />
    </div>` : null}
  </div>`;
}

export function Providers({ days, expanded, onToggle, sort, onSort, order, onOrder }) {
  const spend = usePoll(`/api/usage-providers?days=${days}`, 60000, null);
  const lims = usePoll('/api/limits', 60000, null);
  const sess = usePoll('/api/provider-sessions', 60000, null);
  const [drag, setDrag] = useState(null);                 // какая строка тащится; сброс на drop / dragend
  if (!spend && !lims) return html`<div class="dim" style="margin:10px 14px 0">загрузка…</div>`;
  const fams = (spend && spend.families) || [], tot = (spend && spend.total) || null;
  const rows = sortRows(byAlias(lims, spend), sort, order);
  const move = (from, to) => {
    const names = rows.map(x => x.alias), i = names.indexOf(from), j = names.indexOf(to);
    if (i < 0 || j < 0 || i === j) return;
    names.splice(j, 0, names.splice(i, 1)[0]);
    onOrder(names);
  };
  return html`<h3 style="margin:14px 14px 0">Провайдеры и подписки <small class="dim">лимиты подписок (aia limits) и расход за ${days} д по базе aia usage</small></h3>
    ${fams.length ? html`<div class="pv-fams" style="margin:6px 14px 0">${fams.map(f => html`<span class="lp badge" title=${'провайдеры: ' + f.providers.join(', ')}>${f.family} ${f.share_pct.toFixed(1)}%${'cost_usd' in f ? ' · ' + usd(f.cost_usd) : ''}</span>`)}${tot && tot.requests ? html`<span class="dim">всего ${tot.requests} отв.${tot.subagent_requests ? ' (+' + tot.subagent_requests + ' суб-агентов)' : ''}${tot.cost_usd != null ? ' · ' + usd(tot.cost_usd) : ''}</span>` : null}</div>` : null}
    <div class="pv-sort"><span class="dim">сортировка:</span>${SORTS.map(([k, l]) => html`<span class=${'chip' + (sort === k ? ' on' : '')} onClick=${() => onSort(k)}>${l}</span>`)}</div>
    ${rows.length ? html`<${ProviderCols} />` : null}
    <div class="pv-list">${rows.map(x => html`<${ProviderRow} key=${x.alias} x=${x} days=${days} open=${expanded.includes(x.alias)} onToggle=${() => onToggle(x.alias)} sessions=${sess || {}}
      dragName=${drag} onDragStart=${setDrag} onDragEnd=${() => setDrag(null)} onDragOver=${setDrag} onDrop=${a => { const from = drag; setDrag(null); if (from) move(from, a); }} />`)}</div>
    ${!rows.length ? html`<div class="dim" style="margin:8px 14px 0">данных нет: подписок в конфиге нет, база расхода не читается</div>` : null}
    ${spend && !spend.error && tot && !tot.requests ? html`<div class="dim" style="margin:6px 14px 0">за ${days} д ответов не было</div>` : null}`;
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
  const p = (route && route.params && route.params.p) || '';
  const expanded = p ? p.split(',').filter(Boolean) : [];
  const so = (route && route.params && route.params.so) || '';
  const sort = SORTS.some(s => s[0] === so) ? so : 'spend';
  const [order, setOrder] = useLocal('ui.provOrder', []);           // ручной порядок строк (грипом ⋮⋮), в браузере
  const go = (patch) => navigate('/usage', {
    d: patch.d != null ? patch.d : days,
    p: (patch.p != null ? patch.p : expanded).join(','),
    so: (patch.so != null ? patch.so : sort) === 'spend' ? '' : (patch.so != null ? patch.so : sort),
  });
  const toggle = a => go({ p: expanded.includes(a) ? expanded.filter(x => x !== a) : [...expanded, a] });
  const onOrder = names => { setOrder(names); go({ so: 'manual' }); };
  return html`<div style="flex:1;display:flex;flex-direction:column;min-width:0;min-height:0;overflow:auto">
    <div class="seg" style="margin:10px 14px 0">${DAYS.map(n => html`<span class=${'chip' + (n === days ? ' on' : '')} onClick=${() => go({ d: n })}>${n} д</span>`)}</div>
    <${Providers} days=${days} expanded=${expanded} onToggle=${toggle} sort=${sort} onSort=${k => go({ so: k })} order=${order} onOrder=${onOrder} />
    <${DeepSeek} />
    <${Proxy} />
    <div style="margin:10px 14px 0"><${Models} days=${days} /></div>
    <iframe class="term" style="min-height:70vh" src="http://usage.localhost/" title="Расход агентов (aia dashboard)"></iframe>
    <${Roles} days=${days} /></div>`;
}
