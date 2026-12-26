// Раздел «Агент» карточки сессии: желаемое состояние, плагины с переключателями (в агенте / в сессии), вердикт прохода агентов, проблемы.
// Данные — GET /api/agent/view (ядро: `aia agent show`); правка манифеста — POST /api/agent/set (ядро: `aia agent set`, коммит делает оно само);
// переключатель «в сессии» — тот же POST /api/action {action:'config'}, что у вкладки «Конфигурация». Открыт ли раздел — в адресе: &ag=1.
import { html, usePoll, navigate, useRoute, enc, post, Chev } from '/ui/kit.js';
import { useState } from 'preact/hooks';
import { reportText, docHref, lastHead } from '/views/reporttext.js';

export const SRC = { provider: 'провайдер', agent: 'агент', session: 'сессия' };
const VERDICT = { 'would raise': 'будет поднят', ok: 'в порядке', 'not here': 'живёт не здесь', 'should be off': 'должен быть выключен', asleep: 'спит', 'no recipe': 'нет рецепта, поднять не из чего', backoff: 'пауза после неудачного подъёма' };
const STATE = { running: 'работает', asleep: 'спит', off: 'выключен' };

// «проход агентов» (`aia agent reconcile`): строка вердикта по-русски; пусто или «not managed» — не управляется
export function verdictText(line) {
  const s = String(line || 'not managed');
  if (s === 'not managed') return 'не управляется (в манифесте нет «состояния»)';
  const k = Object.keys(VERDICT).find(x => s === x || s.startsWith(x + ' '));
  return k ? VERDICT[k] + (s.length > k.length ? s.slice(k.length) : '') : s;
}

// запасные провайдеры (`aia fallback`): цепочка и, если сессия сейчас переехала, откуда и куда — только чтение
export function fallbackText(f) {
  const chain = (f && f.chain) || [];
  if (!chain.length) return 'Запасные провайдеры: цепочки нет — сессия остаётся на своём провайдере';
  const mv = f.moved ? ` · сейчас переехала с ${f.moved.from} на ${f.moved.to}` : '';
  return `Запасные провайдеры: ${chain.join(' → ')}${mv}`;
}

// строки плагинов: объединение действующих (провайдер ← агент ← сессия) и записанных в манифесте
export function pluginRows(v) {
  const eff = (v.plugins && v.plugins.effective) || {}, man = (v.plugins && v.plugins.manifest) || {};
  return [...new Set([...Object.keys(eff), ...Object.keys(man)])].sort().map(k => {
    const e = eff[k] || { value: !!man[k], source: 'agent', base: false };
    return { name: k, value: e.value, source: e.source, base: e.base, agent: k in man ? !!man[k] : null, own: e.source === 'session' };
  });
}

export function AgentSection({ name }) {
  const route = useRoute();
  const open = route.params.ag === '1';
  const [tick, setTick] = useState(0);
  const [busy, setBusy] = useState(false); const [note, setNote] = useState(null);
  const v = usePoll(open ? `/api/agent/view?name=${enc(name)}&v=${tick}` : null, 10000, null);
  const toggle = () => navigate(route.path, { ...route.params, ag: open ? '' : '1' });
  const say = (bad, text) => setNote({ bad, text });
  const saveAgent = async items => {                       // манифест: ядро проверяет и коммитит; ошибка — его слова
    if (busy) return;
    setBusy(true); setNote(null);
    try {
      const r = await post('/api/agent/set', { name, items }); const j = await r.json();
      if (!r.ok) say(true, j.error || 'не удалось записать');
      else say(false, j.commit ? 'Записано в манифест, коммит ' + j.commit : 'Манифест: ' + (j.note || 'без изменений'));
    } catch { say(true, 'ошибка запроса к панели'); }
    setBusy(false); setTick(t => t + 1);
  };
  const adopt = async () => {                              // «завести агента»: плоской роли — манифест; ядро пишет и коммитит, раздел перечитывается
    if (busy) return;
    setBusy(true); setNote(null);
    try {
      const r = await post('/api/agent/adopt', { name }); const j = await r.json();
      if (!r.ok) say(true, j.error || 'не удалось завести агента');
      else say(false, j.commit ? 'Агент заведён, коммит ' + j.commit : 'Агент заведён: ' + (j.note || 'манифест записан'));
    } catch { say(true, 'ошибка запроса к панели'); }
    setBusy(false); setTick(t => t + 1);
  };
  const saveSession = async (key, value) => {             // плагин сессии: существующий POST настроек сессии
    if (busy) return;
    setBusy(true); setNote(null);
    try {
      const r = await post('/api/action', { action: 'config', name, changes: { ['plugins.' + key]: value }, dry: false }); const j = await r.json();
      const errs = j.result && j.result.errors || {};
      if (j.error || Object.keys(errs).length) say(true, j.error || Object.values(errs)[0]);
      else say(false, 'Плагин сессии записан; вступит в силу при следующем запуске');
    } catch { say(true, 'ошибка запроса к панели'); }
    setBusy(false); setTick(t => t + 1);
  };
  const hasManifest = !!(v && v.manifest && v.manifest.present);
  const des = (v && v.desired) || {};
  const rows = v && v.known ? pluginRows(v) : [];
  const sel = (id, cur, opts, onPick) => html`<select class="field" id=${id} disabled=${busy} value=${cur} onChange=${ev => onPick(ev.target.value)}>
    ${opts.map(([val, lab]) => html`<option value=${val}>${lab}</option>`)}</select>`;
  return html`<div class="card" id="ag-sec"><div class="row" id="ag-head" style="cursor:pointer" onClick=${toggle}><${Chev} open=${open} /><b>Агент</b>
      ${v && v.known ? html`<span class="dim">${hasManifest ? 'манифест есть' : 'манифеста нет (плоская роль)'}</span>` : null}</div>
    ${!open ? null : !v ? html`<div class="dim">загрузка…</div>` : !v.known ? html`<div class="dim">такого агента движок не знает</div>` : html`
      ${!hasManifest ? html`<div class="dim" id="ag-nomanifest">У агента нет манифеста: желаемого состояния и переключателей агента нет, сессия живёт по настройкам роли и провайдера.</div>
        <div><button class="btn inline" id="ag-adopt" disabled=${busy} title="записать манифест из того, что движок знает об этой роли (описание, провайдер и модель из рецепта); без «состояния» — агент не управляется, пока человек его не задаст" onClick=${adopt}>завести агента</button></div>` : html`
        <div class="fld" id="ag-state"><div class="fl"><span>Желаемое состояние</span><span class="dim">место: ${des.place ? des.place.value : 'local'}</span></div>
          <div class="fc">${sel('ag-state-sel', des.state && des.state.value || '', [['', 'не управляется'], ['running', STATE.running], ['asleep', STATE.asleep], ['off', STATE.off]],
            val => saveAgent({ state: val || null }))}
          ${sel('ag-sleep-sel', des.sleep && des.sleep.value != null ? (des.sleep.value ? 'on' : 'off') : '', [['', 'сон по умолчанию'], ['on', 'спать ночью'], ['off', 'не спать ночью']],
            val => saveAgent({ sleep: val || null }))}</div></div>`}
      <div id="ag-reconcile" class="dim">Проход агентов: ${verdictText(v.reconcile)}</div>
      <div id="ag-report" class=${v.report && v.report.stale ? 'bad' : 'dim'}>${reportText(v.report)}${v.report && v.report.present ? html` · <a href=${docHref(v.report.path)}>открыть report.md</a>` : null}</div>
      ${lastHead(v.report && v.report.last) ? html`<div id="ag-report-last" class="dim"><a href=${lastHead(v.report.last).href}>Последний отчёт (report-last.md)</a><pre>${lastHead(v.report.last).head}</pre></div>` : null}
      <div id="ag-fallback" class="dim">${fallbackText(v.fallback)}</div>
      ${rows.length ? html`<table id="ag-plugins"><thead><tr><td>Плагин</td><td title="записывается в манифест агента">в агенте</td><td title="своё значение сессии; действует после запуска">в сессии</td><td>действует</td></tr></thead><tbody>
        ${rows.map(p => html`<tr data-plugin=${p.name}><td>${p.name}</td>
          <td>${hasManifest ? html`<input type="checkbox" class="pl-agent" disabled=${busy} checked=${p.agent != null ? p.agent : p.base} onChange=${ev => saveAgent({ ['plugins.' + p.name]: ev.target.checked })} />
            ${p.agent != null ? html`<button class="btn inline pl-agent-off" disabled=${busy} title="убрать запись из манифеста" onClick=${() => saveAgent({ ['plugins.' + p.name]: null })}>снять</button>` : null}` : html`<span class="dim">—</span>`}</td>
          <td>${v.recipe ? html`<input type="checkbox" class="pl-sess" disabled=${busy} checked=${p.value} onChange=${ev => saveSession(p.name, ev.target.checked ? 'on' : 'off')} />
            ${p.own ? html`<button class="btn inline pl-sess-off" disabled=${busy} title="убрать своё значение сессии" onClick=${() => saveSession(p.name, null)}>снять</button>` : null}` : html`<span class="dim">нет рецепта</span>`}</td>
          <td>${p.value ? 'вкл' : 'выкл'} <i class="src">${SRC[p.source] || p.source}</i></td></tr>`)}</tbody></table>
        <div class="dim">Переключатели действуют при следующем запуске сессии.</div>` : html`<div class="dim">плагинов нет</div>`}
      ${(v.problems || []).length ? html`<div id="ag-problems">${v.problems.map(x => html`<div class=${x.startsWith('error') ? 'bad' : 'dim'}>⚠ ${x}</div>`)}</div>` : null}
      ${note ? html`<div id="ag-note" class=${note.bad ? 'bad' : 'dim'}>${note.text}</div>` : null}`}</div>`;
}
