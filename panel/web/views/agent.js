// Карточка агента — панель справа на странице «Сессии» (адрес: &a=имя): управление, контекст, расход, пробуждения, лента ящика.
import { finish, runAction } from '/ui/actions.js';
import { html, usePoll, navigate, useRoute, enc, dec, fmtIdle, statusClass, statusLabel, post, Chev } from '/ui/kit.js';
import { useState, useEffect, useRef } from 'preact/hooks';
import { Lines, Bars, Legend, fmtTok } from '/ui/chart.js';
import { ModelSpend } from '/ui/models.js';
import { Config } from '/views/config.js';
import { AgentSection } from '/views/agentsec.js';
import { ModelInput, ProviderSelect, modelProblem } from '/ui/modelfield.js';
import { Modal } from '/ui/modal.js';
import { dialogConfirm } from '/ui/dialog.js';
import { AskRow } from '/ui/asks.js';
import { openLink } from '/views/sessions/links.js';

// URL в тексте ленты ящика → кликабельные ссылки: клик открывает через панель (POST /api/open), как в терминале и доке.
const URL_RE = /https?:\/\/[^\s"'<>`()[\]{}]+/g;
const linkText = s => {
  const t = String(s == null ? '' : s); const out = []; let i = 0; let m;
  URL_RE.lastIndex = 0;
  while ((m = URL_RE.exec(t))) {
    const url = m[0].replace(/[.,;:!?]+$/, '');
    if (m.index > i) out.push(t.slice(i, m.index));
    out.push(html`<a href=${url} onClick=${e => { e.preventDefault(); openLink(url); }}>${url}</a>`);
    i = m.index + url.length; URL_RE.lastIndex = i;
  }
  if (i < t.length) out.push(t.slice(i));
  return out;
};

const when = iso => { try { const d = new Date(iso); return d.toLocaleString('ru-RU', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }); } catch { return iso || ''; } };
// провайдер live-сессии: её AIA_LAUNCHER (`claude-go` → go, `claude-minimax` → minimax); пусто — обычный claude
const provOf = x => !x || x.launcher === undefined ? '' : ['mcode', 'codex'].includes(x.launcher) ? x.launcher : x.launcher ? x.launcher.replace('claude-', '') : 'claude';
const isExt = x => !!x && ['mcode', 'codex'].includes(x.launcher);
const money = v => '$' + v.toFixed(v < 1 ? 3 : 2);
const limitStr = lp => { const ks = Object.keys(lp || {}); return ks.length ? ks.map(k => k + ' ' + Number(lp[k]).toFixed(1) + '%').join(' · ') : ''; };
const ago = s => s == null ? '—' : fmtIdle(s) + ' назад';

// Управление: те же команды, что у человека (`aia up|restart run|close`); сначала показ (--dry), выполнение — после подтверждения.
// Удалённый агент: только перезапуск и закрытие, и только те, что оператор задал в конфиге узла (actions); показ команды → подтверждение
function RemoteControls({ name, ops }) {
  const [busy, setBusy] = useState(false); const [res, setRes] = useState(null);
  const act = async (action, label) => {
    setBusy(true); setRes(null);
    try {
      const show = await (await post('/api/action', { action, name, dry: true })).json();
      if (show.error) { setRes({ out: show.error, rc: 1 }); return; }
      if (!await dialogConfirm(`${label} «${name}»?\n\n${show.out || show.cmd}`)) return;
      setRes({ out: 'выполняется…', rc: null });
      setRes(await finish(await post('/api/action', { action, name, dry: false })));
    } catch (e) { setRes({ out: 'ошибка запроса', rc: 1 }); } finally { setBusy(false); }
  };
  return html`<div class="card"><b>Управление</b>
    <div class="row">${ops.includes('restart') ? html`<button disabled=${busy} onClick=${() => act('restart', 'Перезапустить')}>Перезапустить</button>` : null}
      ${ops.includes('close') ? html`<button disabled=${busy} onClick=${() => act('close', 'Закрыть сессию')}>Закрыть сессию</button>` : null}</div>
    ${res && html`<pre class=${'res' + (res.rc ? ' bad' : '')}>${res.out}</pre>`}</div>`;
}

// «Копия…»: новая именованная сессия из рецепта этой (роль, учётка, провайдер, флаги, настройки; новый разговор, новый дом).
// Два шага, как у всех действий: показ (dry) → «Создать копию» → при успехе «Поднять». Имя — как у «Нового агента»; адрес не меняется (окно временное).
const COPY_NAME = /^[a-z0-9][a-z0-9-]{0,59}$/;
function CopyDialog({ name, onClose }) {
  const [to, setTo] = useState(''); const [shown, setShown] = useState(null); const [res, setRes] = useState(null); const [up, setUp] = useState(null); const [busy, setBusy] = useState(false);
  const problem = !to ? '' : COPY_NAME.test(to) ? '' : 'имя: строчные латинские буквы, цифры и дефис, не длиннее 60 знаков';
  const edit = v => { setTo(v.trim()); setShown(null); setRes(null); setUp(null); };
  const call = async (action, who, dry, extra = {}) => finish(await post('/api/action', { action, name: who, dry, ...extra }));   // like Controls.act: a {job} answer is waited for, rc shown as it is
  const show = async () => {
    setBusy(true);
    try { const j = await call('copy', name, true, { to }); setShown(j.error ? { rc: 1, out: j.error } : j); } catch { setShown({ rc: 1, out: 'ошибка запроса к панели' }); }
    setBusy(false);
  };
  const create = async () => {
    setBusy(true);
    try { const j = await call('copy', name, false, { to }); setRes(j.error ? { rc: 1, out: j.error } : j); } catch { setRes({ rc: 1, out: 'ошибка запроса к панели' }); }
    setBusy(false);
  };
  const raise = async () => {
    setBusy(true); setUp({ out: 'выполняется…', rc: null });
    try { const j = await call('up', to, false); setUp(j.error ? { rc: 1, out: j.error } : j); } catch { setUp({ rc: 1, out: 'ошибка запроса к панели' }); }
    setBusy(false);
  };
  const made = res && res.rc === 0;
  const what = r => r && r.result && r.result.copied ? 'Возьмётся из рецепта: ' + r.result.copied.join(', ') + '. Разговор новый, дом создастся при запуске.' : '';
  return html`<${Modal} title=${'Копия «' + name + '»'} onClose=${() => { if (!busy) onClose(); }}
    actions=${html`<button class="btn inline" id="cp-cancel" disabled=${busy} onClick=${onClose}>${made ? 'Закрыть' : 'Отмена'}</button>
      ${made ? html`<button class="btn inline" id="cp-up" disabled=${busy || (up && up.rc === 0)} onClick=${raise}>Поднять «${to}»</button>`
        : shown && shown.rc === 0 ? html`<button id="cp-go" class="btn inline danger" disabled=${busy} onClick=${create}>Создать копию</button>`
        : html`<button class="btn inline" id="cp-show" disabled=${busy || !to || !!problem} onClick=${show}>Показать</button>`}`}>
    <div>Новая сессия — копия <b class="nm">${name}</b> без разговора.</div>
    <label>Новое имя<br /><input id="cp-name" class="field" value=${to} disabled=${busy || made} placeholder="например, ${name}-2" autocomplete="off" style="width:100%"
      onInput=${e => edit(e.target.value)} onKeyDown=${e => { if (e.key === 'Enter' && to && !problem && !busy && !shown) show(); }} /></label>
    ${problem ? html`<div class="err" id="cp-problem">${problem}</div>` : null}
    ${shown ? html`<pre class=${'res' + (shown.rc ? ' bad' : '')} id="cp-shown">${shown.rc ? 'Нельзя\n' : ''}${shown.rc ? (shown.out || '').trim().slice(-400) : what(shown)}</pre>` : null}
    ${res ? html`<pre class=${'res' + (res.rc ? ' bad' : '')} id="cp-res">${res.rc ? 'Не удалось\n' + (res.out || '').trim().slice(-400) : 'Готово: сессия «' + to + '» создана, но не запущена.'}</pre>` : null}
    ${up ? html`<pre class=${'res' + (up.rc ? ' bad' : '')} id="cp-up-res">${up.rc === null ? up.out : up.rc ? 'Не поднялась\n' + (up.out || '').trim().slice(-400) : 'Поднята: ' + to}</pre>` : null}
  <//>`;
}

// Разовый запуск из обзора: провайдер и модель для ▶ / ⟳ в шапке (в рецепт не пишутся; постоянные — во вкладке «Конфигурация»)
function Controls({ provider, model, setProvider, setModel }) {
  return html`<div class="card"><b>Разовый запуск</b><div class="dim">провайдер и модель для ▶ / ⟳ в шапке; постоянные — во вкладке «Конфигурация»</div>
    <div class="row">${ProviderSelect({ id: 'ctl-provider', value: provider, onChange: setProvider, empty: 'провайдер: как в рецепте', title: 'провайдер; пусто — как в рецепте' })}</div>
    <div class="row">${ModelInput({ id: 'ctl-model', value: model, onInput: setModel, provider, placeholder: 'модель: как в рецепте/роли', title: 'модель (--model) для запуска; пусто — как в рецепте/роли; можно ввести свою', style: 'flex:1;min-width:0' })}</div>
    ${modelProblem(model) ? html`<div class="err">${modelProblem(model)}</div>` : null}</div>`;
}

// Параметры сессии: только чтение; данные собирает collectors/params.py (группы строк «название — значение», пустое — «не задано»)
function Params({ p }) {
  if (!p || !(p.groups || []).length) return html`<div class="card params"><b>Параметры сессии</b><div class="dim">${p && p.error ? 'не удалось прочитать' : 'нет данных (ни процесса, ни рецепта)'}</div></div>`;
  const val = v => v == null || v === '' || (Array.isArray(v) && !v.length) ? html`<span class="unset">не задано</span>` : Array.isArray(v) ? v.join(', ') : String(v);
  return html`<details class="card params"><summary><${Chev} /><b>Параметры сессии${p.by_recipe ? html` <span class="by">· по рецепту (процесса нет)</span>` : null}</b></summary>
    ${p.groups.map(g => html`<h4>${g.title}</h4><table><tbody>${g.rows.map(r => html`<tr><td>${r.label}</td><td>${val(r.value)}</td></tr>`)}</tbody></table>`)}</details>`;   // folded by default: the blocks about the session's work come first
}

const DAYS = [1, 3, 7, 14];
const CAUSE = { mailbox: 'ящик', background: 'фон', 'tool-wait': 'после инструмента', user: 'вы', unknown: '?' };
const idleFmt = s => s == null ? '' : s < 90 ? Math.round(s) + ' с' : s < 5400 ? Math.round(s / 60) + ' мин' : (s / 3600).toFixed(1) + ' ч';

export function Agent({ name, onClose }) {
  const route = useRoute();                                   // вкладка карточки — в адресе: &ct=cfg («Конфигурация»), пусто — «Обзор»
  const days = DAYS.includes(+route.params.d) ? +route.params.d : 3;   // период расхода — в адресе: &d=7 (3 — умолчание, не пишется); один на страницу, как в «Расходах»
  const setDays = d => navigate(route.path, { ...route.params, d: d === 3 ? '' : d });
  const [seenCfg, setSeenCfg] = useState(false); const [dirty, setDirty] = useState(false);
  const a = usePoll(name ? `/api/agent?name=${enc(name)}` : null, 5000, null);
  const [askTick, setAskTick] = useState(0);
  const aq = usePoll(name ? `/api/asks?name=${enc(name)}&n=${askTick}` : null, 5000, null);   // open questions of this session (no `ask` in aimost: nothing is drawn)
  const [askOpen, setAskOpen] = useState('');
  const tree = usePoll('/api/tree', 3000, { groups: [] });
  const items = tree.groups.flatMap(g => g.items.map(i => ({ ...i, group: g.name })));
  const it = items.find(i => i.name === name);
  const remote = !!(it && it.remote) || !!(a && a.remote);
  const r = usePoll(name && !remote ? `/api/role?name=${enc(name)}&days=${days}` : null, 20000, null);   // расхода удалённого агента пока нет: узел его не отдаёт
  const has = r && r.summary;
  const cost = has && r.summary.cost_usd != null ? r.summary.cost_usd + (r.summary.cost_usd_subagents || 0) : null;   // есть только если отвечала модель с прайсом (DeepSeek)
  const prs = has ? (r.providers || []) : [];                                                                    // по подпискам: $ и % от лимита её окон
  const win = a && a.window && a.window.tokens || null;       // предел окна контекста процесса — отдельной линией и верхней границей графика
  const ctx = has && (r.context || []).flatMap(c => c.points).sort((a, b) => a[0] - b[0]);   // сессии идут от новых к старым: точки склеиваем по времени, иначе uPlot рисует пилу поперёк
  const rows = has ? r.feed.rows : [];
  const daily = has ? r.daily : [];
  const series = has && r.series || [];
  const canCfg = !!a && !remote && !isExt(it);   // удалённые агенты и mcode — без формы
  const cfg = canCfg && route.params.ct === 'cfg';
  useEffect(() => { if (cfg) setSeenCfg(true); }, [cfg]);
  const setTab = v => navigate(route.path, { ...route.params, ct: v });
  const [ctl, setCtl] = useState({ provider: '', model: '' });         // разовый провайдер/модель обзора — для ▶ / ⟳ в шапке
  const [copying, setCopying] = useState(false);
  const cfgApi = useRef({}); const [cfgHdr, setCfgHdr] = useState(null);   // Config: что доступно в шапке (сохранить/запустить)
  const [hdrBusy, setHdrBusy] = useState(''); const [hdrErr, setHdrErr] = useState('');
  const hdrRun = async action => {                             // обзор: ▶ / ⟳ / закрыть — как в карточке «Разовый запуск», через подтверждение
    if (hdrBusy) return;
    setHdrErr(''); setHdrBusy(action);
    const label = action === 'up' ? 'Запустить' : action === 'restart' ? 'Перезапустить' : 'Закрыть сессию';
    const extra = action === 'close' ? {} : { provider: ctl.provider, model: ctl.model };
    let r = null;
    try { r = await runAction(action, name, { label, ask: true, ...extra }); } catch (e) { r = { rc: 1, out: 'ошибка запроса к панели' }; }
    setHdrBusy('');
    if (r && r.rc) setHdrErr((r.out || 'не удалось').trim().slice(-400));
    return r;
  };
  const half = days <= 3 ? 1800 : 10800;                      // корзина 1 ч (до 3 дней) или 6 ч; столбик стоит в её середине
  const flowBars = [{ label: 'кэш: чтение', color: '#8a909c', ys: series.map(x => x.cache_read) }, { label: 'кэш: запись', color: '#e0933a', ys: series.map(x => x.cache_write) },
    { label: 'вход', color: '#6a8ad0', ys: series.map(x => x.input) }, { label: 'вывод', color: '#4ec07a', ys: series.map(x => x.output) }];
  const hitLines = [{ label: 'доля кэша, %', color: '#8a909c', ys: series.map(x => x.hit == null ? null : Math.round(x.hit * 1000) / 10) }, { label: 'порог 80%', color: '#e0933a', dash: [6, 4], width: 1, ys: series.map(() => 80) }];
  if (remote) {                                               // удалённый агент: только то, что отдал узел; управления, расхода и ящика нет
    const x = a || it || {};
    return html`<div class="drawer">
      <div class="dhead"><h2><span class=${'dot ' + (it ? statusClass(it.status) : '')}></span> ${x.mark ? x.mark + ' ' : ''}${name}
        <small>${statusLabel(x.status)} · узел ${x.node}</small>
        <span class="btn" title="закрыть карточку" onClick=${onClose}>✕</span></h2></div>
      <div class="cards">
        <div class="card"><b>Удалённый агент</b><div>узел ${x.node}${it && (it.term || (it.ops || []).length) ? '' : ': только чтение'}</div>${x.down ? html`<div class="bad">узел недоступен — показан последний ответ</div>` : null}${x.stale ? html`<div class="bad">данные устарели — узел давно не отвечал</div>` : null}<div class="dim">${it && (it.term || (it.ops || []).length) ? 'терминал и управление — те, что заданы в конфиге узла; ' : 'управление и терминал не настроены в конфиге узла; '}расход и график появятся, когда узел начнёт их отдавать</div></div>
        ${it && (it.ops || []).length ? html`<${RemoteControls} name=${name} ops=${it.ops} />` : null}
        <div class="card"><b>Модель и контекст</b><div>${x.model || '—'} ${provOf(x) ? html`<span class="lc" title="провайдер">${provOf(x)}</span>` : null}</div>${x.ctx != null ? html`<div>контекст занят на ${x.ctx}%</div>` : null}</div>
        <div class="card"><b>Сессия</b>${x.idle != null ? html`<div>статус сменился ${ago(x.idle)}</div>` : null}${x.cwd ? html`<div class="dim">${x.cwd}</div>` : null}<div>непрочитано в ящике: ${x.unread || 0}</div></div>
      </div></div>`;
  }
  const live = !!(a && a.live);
  const runTitle = cfg ? (live ? 'Перезапустить с этими настройками' : 'Запустить с этими настройками') : (live ? 'Перезапустить' : 'Запустить');
  const runDisabled = cfg ? (!cfgHdr || cfgHdr.busy || !cfgHdr.canRun) : (!!hdrBusy || !a || !!modelProblem(ctl.model));
  const runClick = () => { if (cfg) { cfgApi.current.openRestart && cfgApi.current.openRestart(); } else hdrRun(live ? 'restart' : 'up'); };
  return html`<div class="drawer">
    <div class="dhead">
    <h2><span class=${'dot ' + (it ? statusClass(it.status) : '')}></span> ${it && it.mark ? it.mark + ' ' : ''}${name}
      ${a && a.identity ? html`<i class="tag badge" id="ct-identity" title="учётка: аккаунт, под которым работает агент">${a.identity}</i>` : null}
      ${it && html`<small>${statusLabel(it.status)} · ${it.group} · ${it.mux}</small>`}
      <span class="btn" title="закрыть карточку" onClick=${onClose}>✕</span></h2>
    <div class="hdrow">
    ${canCfg ? html`<div class="seg ctsw" id="ct-switch"><span id="ct-ov" class=${'chip' + (cfg ? '' : ' on')} onClick=${() => setTab('')}>Обзор</span>
      <span id="ct-cfg" class=${'chip' + (cfg ? ' on' : '')} onClick=${() => setTab('cfg')}>Конфигурация${dirty ? html`<i class="tag warn badge">есть несохранённое</i>` : null}</span></div>` : null}
    ${canCfg ? html`<span class="hacts" id="hdr-actions">
      ${cfg ? html`<button class="ibtn" id="cfg-save" title="Сохранить настройки" disabled=${!cfgHdr || cfgHdr.busy || !cfgHdr.canSave} onClick=${e => { e.stopPropagation(); cfgApi.current.save && cfgApi.current.save(); }}>💾</button>` : null}
      <button class="ibtn" id="cfg-restart" title=${runTitle} disabled=${runDisabled} onClick=${e => { e.stopPropagation(); runClick(); }}>${live ? '⟳' : '▶'}</button>
      <button class="ibtn" id="ctl-copy" title="Копия… (новая сессия из рецепта этой)" disabled=${!!hdrBusy} onClick=${e => { e.stopPropagation(); setCopying(true); }}>⧉</button>
      ${live ? html`<button class="ibtn" id="hdr-close" title="Закрыть сессию" disabled=${!!hdrBusy} onClick=${e => { e.stopPropagation(); hdrRun('close'); }}>⏻</button>` : null}
    </span>` : null}
    </div>
    ${hdrErr ? html`<div class="bad" id="hdr-err">${hdrErr}</div>` : null}
    </div>
    ${canCfg && (cfg || seenCfg) ? html`<div style=${cfg ? '' : 'display:none'}><${Config} key=${name} name=${name} visible=${cfg} onDirty=${setDirty} api=${cfgApi} onHdr=${setCfgHdr} /><${Params} p=${a && a.params} /></div>` : null}
    <div style=${cfg ? 'display:none' : ''}>${!a ? html`<div class="dim">загрузка…</div>` : html`
    <div class="cards">
      ${a.focus ? html`<div class="card" id="ct-focus"><b>Фокус <small class="dim">focus.md · что сейчас и что дальше</small></b><div style="white-space:pre-wrap">${a.focus}</div></div>` : null}
      ${canCfg ? html`<${AgentSection} key=${name} name=${name} />` : null}
      <div class="card"><b>Сессия</b>${it && isExt(it) ? (it.live === false ? html`<div class="dim">процесса нет — не запущена (${it.launcher})</div>` : html`<div>${it.mark ? it.mark + ' ' : ''}${statusLabel(it.status)}${it.idle != null ? ' · ' + ago(it.idle) : ''}</div><div class="dim">${it.launcher}${it.tsession ? ' · tmux ' + it.tsession : ''}</div>`) : a.live ? html`<div>запущена ${ago(a.started_ago)}</div><div>статус сменился ${ago(a.status_ago)}</div><div class="dim">pid ${a.pid} · Claude Code ${a.version}</div><div class="dim">${a.cwd}</div>` : html`<div class="dim">процесса нет — не запущена</div>`}</div>
      <div class="card"><b>Модель и контекст</b><div>${it && it.model || (has && r.models[0] && r.models[0].model) || '—'} ${provOf(it) ? html`<span class="lc" title="провайдер">${provOf(it)}</span>` : null}</div>${it && it.ctx != null ? html`<div>контекст занят на ${it.ctx}%</div>` : null}${has ? html`<div class="dim">сжатий за ${days} д: ${r.compacts_total}</div>` : null}</div>
      <div class="card"><b>Расход за ${days} д</b>${has && cost != null ? html`<div title="по прайсу провайдера (пик и непик по времени ответа); баланс на сайте провайдера обновляется с задержкой">расход за ${days} д: ${money(cost)} по прайсу</div>` : null}${prs.length ? html`<div class="prov-spend" title="по подпискам: $ по прайсу (модели с ценой); % — оценка доли роли в окнах лимита подписки (как aia usage report)">${prs.map(p => html`<div><b>${p.provider}</b>${'cost_usd' in p ? ' · ' + money(p.cost_usd) : ''}${limitStr(p.limit_pct) ? html` · <span class="dim" title="доля роли в лимите подписки: used_percent × токены роли в окне / токены подписки">${limitStr(p.limit_pct)}</span>` : null}</div>`)}</div>` : null}${has ? html`<div>вывод ${fmtTok(r.summary.tokens.output)} · ответов ${r.summary.requests}</div><div class="dim">чтение кэша ${fmtTok(r.summary.tokens.cache_read)} · субагентов ${r.subagents_total}</div><div class="dim">пробуждения: ${Object.entries(r.causes).map(([k, v]) => (CAUSE[k] || k) + ' ' + v).join(' · ')}</div>` : html`<div class="dim">нет данных дашборда</div>`}</div>
      ${it && isExt(it) ? html`<div class="card"><b>Управление</b><div class="row">
        ${it.live === false ? html`<button id="mcode-up" disabled=${!!hdrBusy} onClick=${e => { e.stopPropagation(); hdrRun('up'); }}>▶ Поднять</button>`
          : html`<button id="mcode-restart" disabled=${!!hdrBusy} onClick=${e => { e.stopPropagation(); hdrRun('restart'); }}>↻ Перезапустить</button>
                 <button id="mcode-close" disabled=${!!hdrBusy} onClick=${e => { e.stopPropagation(); hdrRun('close'); }}>✕ Закрыть сессию</button>`}
        ${hdrBusy ? html`<span class="dim">выполняется…</span>` : null}</div></div>` : html`<${Controls} provider=${ctl.provider} model=${ctl.model} setProvider=${p => setCtl(c => ({ ...c, provider: p }))} setModel=${m => setCtl(c => ({ ...c, model: m }))} />`}
      ${aq && aq.available && aq.asks.length ? html`<div class="card" id="ct-asks"><b>❓ Вопросы агента <small class="dim">${aq.asks.length}</small></b>
        <div class="list">${aq.asks.map(x => html`<${AskRow} a=${x} open=${askOpen === x.q || aq.asks.length === 1} onToggle=${() => setAskOpen(askOpen === x.q ? '' : x.q)} onDone=${() => setAskTick(askTick + 1)} />`)}</div></div>` : null}
      <div class="card"><b>Ящик</b><div>непрочитано: ${a.inbox.unread} из ${a.inbox.total}</div>${a.inbox_mode ? html`<div id="ct-inbox-mode">режим ящика: ${a.inbox_mode.mode}${a.inbox_mode.value === 'auto' ? ' (auto → ' + a.inbox_mode.mode + ')' : ' (личный ' + a.inbox_mode.value + ')'} · ${a.inbox_mode.source}</div>` : null}</div>
      ${canCfg ? null : html`<${Params} p=${a.params} />`}   // no configuration tab (remote, mcode): the block stays in the overview
    </div>
    <div class="seg">${[1, 3, 7, 14].map(d => html`<span class=${'chip' + (d === days ? ' on' : '')} onClick=${() => setDays(d)}>${d} д</span>`)}</div>
    ${has && ctx.length ? html`<h3>Контекст сессии <small class="dim">токенов в окне; провалы — сжатия; красная линия — предел окна${win ? ' ' + fmtTok(win) : ''}</small></h3><${Lines} xs=${ctx.map(p => p[0])} ymax=${win} lines=${[{ label: 'контекст', color: '#6a8ad0', ys: ctx.map(p => p[1]), fill: '#6a8ad022' }, ...(win ? [{ label: 'предел окна', color: '#f14c4c', dash: [6, 4], width: 1, ys: ctx.map(() => win) }] : [])]} />` : null}
    ${series.length ? html`<h3>Передача токенов и кэш <small class="dim">ответы агента за корзину ${days <= 3 ? '1 ч' : '6 ч'}; доля кэша = чтение / (вход + запись + чтение)</small></h3>
      <${Bars} xs=${series.map(x => x.t + half)} step=${half * 2} bars=${flowBars} />
      <${Legend} items=${flowBars} />
      <h3>Доля кэша <small class="dim">% промпта, прочитанного из кэша; штрих — 80%</small></h3>
      <${Lines} xs=${series.map(x => x.t + half)} lines=${hitLines} ymax=${100} yfmt=${v => v + '%'} height=${110} />
      <${Legend} items=${[{ label: 'доля кэша', color: '#8a909c' }, { label: 'порог 80%', color: '#e0933a' }]} />` : null}
    ${has && r.by_model ? html`<${ModelSpend} byModel=${r.by_model} series=${r.series_by_model} days=${days} />` : null}
    ${daily.length ? html`<h3>Расход по дням <small class="dim">взвешенные токены (как в дашборде)</small></h3><table class="tbl"><tbody>${daily.map(d => html`<tr><td>${d.day}</td><td>${fmtTok(Math.round(d.eq))}</td><td class="dim">ответов ${d.requests}</td>${cost != null ? html`<td class="dim">${d.cost_usd != null || d.cost_usd_subagents != null ? money((d.cost_usd || 0) + (d.cost_usd_subagents || 0)) : ''}</td>` : null}</tr>`)}</tbody></table>` : null}
    ${rows.length ? html`<h3>Пробуждения <small class="dim">последние ${Math.min(rows.length, 25)} из ${r.feed.total}</small></h3>
      <table class="tbl"><thead><tr><th>когда</th><th>причина</th><th>простой</th><th>вывод</th><th>кэш</th><th>контекст</th></tr></thead><tbody>${rows.slice(0, 25).map(w => html`<tr><td>${w.at}</td><td style="text-align:left">${CAUSE[w.cause] || w.cause}</td><td>${idleFmt(w.idle)}</td><td>${fmtTok(w.tokens.output)}</td><td>${w.cold ? 'холодный' : '—'}</td><td>${fmtTok(w.ctx)}</td></tr>`)}</tbody></table>` : null}
    <h3>Лента ящика <small class="dim">последние ${a.inbox.events.length}</small></h3>
    <div class="feed">${a.inbox.events.map(e => html`<div class=${'ev' + (e.read ? '' : ' unread')}><span class="dim">${when(e.at)}</span> <b>${e.from}</b> <small class="dim">${e.kind}</small><div>${linkText(e.text)}</div></div>`)}
      ${!a.inbox.events.length && html`<div class="dim">ящик пуст</div>`}</div>`}</div>
    ${copying ? html`<${CopyDialog} name=${name} onClose=${() => setCopying(false)} />` : null}
  </div>`;
}
