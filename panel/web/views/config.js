// Вкладка «Конфигурация» карточки агента: форма настроек сессии из GET /api/session-config (движок — `aia session show`).
// «Сохранить» шлёт только изменённые поля через POST /api/action {action:'config'} (обратимо, без окна); перезапуск — в окне подтверждения.
import { html, post } from '/ui/kit.js';
import { finish, track } from '/ui/actions.js';
import { useState, useEffect, useRef } from 'preact/hooks';
import { Modal } from '/ui/modal.js';
import { ModelInput, MODEL_RE, MODEL_RULE, modelsOf, modelForProvider } from '/ui/modelfield.js';

const SRC = { session: 'своё', agent: 'из агента', role: 'роль', provider: 'провайдер', config: 'конфиг', default: 'по умолчанию', recipe: 'рецепт' };
const OPT = { off: 'выкл', remind: 'напомнить', force: 'принудительно', compact: '/compact', clear: '/clear', cli: 'терминал', chat: 'чат', auto: 'авто', block: 'блок', default: 'по умолчанию' };
const GROUPS = [
  ['Запуск', [['provider', 'Провайдер', 'select'], ['identity', 'Учётка', 'select'], ['model', 'Модель', 'model'], ['cwd', 'Каталог', 'text'], ['args', 'Доп. флаги (args)', 'text']]],
  ['Контекст', [['window', 'Окно контекста, токенов', 'num'], ['tiers', 'Пороги контекста, %', 'tiers']]],
  ['Пинг по простою', [['ping.mode', 'Режим', 'select'], ['ping.action', 'Действие сброса', 'select'], ['ping.pct', 'Порог заполнения, %', 'num'], ['ping.tokens', 'Порог, токенов', 'num'],
    ['ping.lead', 'Запас, с', 'num'], ['ping.growth', 'Минимальный прирост, токенов', 'num'], ['ping.period', 'Пауза между пингами, с', 'num']]],
  ['Прочее', [['inbox_mode', 'Режим ящика', 'select'], ['home', 'Дом сессии (каталог)', 'text'], ['reply_shape', 'Проверка формы ответа', 'select']]],
];
const LABEL = Object.fromEntries(GROUPS.flatMap(g => g[1]).map(([k, l]) => [k, l]));
const NO_CLEAR = ['provider', 'cwd', 'inbox_mode'];           // у них нет «по умолчанию»: движок отказывает
// ключи, которые слой «агент» манифеста принимает (`session_settings.KEYS`): кнопка «сделать умолчанием агента» только у них
export const AGENT_KEY = k => k === 'tiers' || k === 'window' || k === 'model' || k.startsWith('ping.');
const TIER_NAMES = ['совет', 'требование', 'автосжатие'];

const norm = v => Array.isArray(v) ? v.map(String).join(',') : v == null ? '' : String(v);
// «чужая» модель сессии: её нет ни в списке нового провайдера, ни среди алиасов Claude (opus/sonnet/haiku);
// список провайдера ещё не загружен (пуст) — не судим
export const foreignModel = (provider, model) => {
  if (!model || ['opus', 'sonnet', 'haiku'].includes(model)) return false;
  const list = modelsOf(provider);
  return list.length > 0 && !list.includes(model);
};
// что отправить по полю: undefined — не менялось; null — сбросить; строка — новое значение
export function changeOf(e, d) {
  if (d === undefined) return undefined;
  if (d === null) return e.own == null ? undefined : null;
  return norm(d) === norm(e.own != null ? e.own : e.value) ? undefined : (Array.isArray(d) ? d.join(',') : d);
}
// проверка на клиенте теми же границами; решает сервер
export function problem(k, e, d) {
  if (d == null) return '';
  const whole = s => /^\d+$/.test(String(s).trim());
  if (k === 'tiers') {
    if (!d.every(whole)) return 'три целых числа';
    const n = d.map(Number);
    return n.some(x => x < 1 || x > 100) ? 'каждое от 1 до 100' : (n[0] > n[1] || n[1] > n[2]) ? 'по возрастанию: совет ≤ требование ≤ автосжатие' : '';
  }
  if (e.range) return whole(d) && +d >= e.range[0] && +d <= e.range[1] ? '' : `целое от ${e.range[0]} до ${e.range[1]}`;
  if (k === 'model') return MODEL_RE.test(d) ? '' : MODEL_RULE;
  if (k === 'cwd' || k === 'home') return String(d).trim() ? '' : 'нужен путь';
  return '';
}

export function Config({ name, visible, onDirty, api, onHdr }) {
  const [data, setData] = useState(null); const [loadErr, setLoadErr] = useState('');
  const [draft, setDraft] = useState({}); const [errors, setErrors] = useState({});
  const [busy, setBusy] = useState(false); const [note, setNote] = useState(null);
  const [saved, setSaved] = useState([]);                       // launch-time keys saved here and not yet restarted
  const [written, setWritten] = useState([]);                 // keys already stored when a later write failed
  const busyRef = useRef(false), runRef = useRef(false);     // a second click or Enter before the re-render does nothing
  const [modal, setModal] = useState(null);                     // {dry, res, busy}
  const [fix, setFix] = useState(null);                         // «Починить обёртку…»: {name, dry, dryRc, res, busy, fixed}
  const [ident, setIdent] = useState(null);                     // контракт обёртки выбранной учётки: {name, ok, missing}
  const [hasManifest, setHasManifest] = useState(false);     // у агента этой сессии есть папка с манифестом: кнопка «сделать умолчанием агента»
  const [idTick, setIdTick] = useState(0);                      // +1 после починки или отката: перечитать проверку
  const fixRef = useRef(false);
  const load = async () => {
    try {
      const r = await fetch('/api/session-config?name=' + encodeURIComponent(name)); const j = await r.json();
      if (!r.ok) { setLoadErr(j.error || 'не удалось прочитать настройки'); return; }
      setLoadErr(''); setData(j);
    } catch { setLoadErr('ошибка запроса к панели'); }
  };
  const loadManifest = async () => {
    try { const r = await fetch('/api/agent/view?name=' + encodeURIComponent(name)); const j = r.ok ? await r.json() : null; setHasManifest(!!(j && j.manifest && j.manifest.present)); } catch { setHasManifest(false); }
  };
  useEffect(() => { if (visible) { load(); loadManifest(); } }, [name, visible]);
  const makeDefault = async (k, e) => {                      // копирует своё значение сессии в манифест агента; своё значение остаётся
    if (busyRef.current) return;
    busyRef.current = true; setBusy(true); setNote(null);
    try {
      const r = await post('/api/agent/set', { name, items: { ['session.' + k]: norm(e.own) } }); const j = await r.json();
      setNote(r.ok ? { text: 'Умолчание агента: ' + (LABEL[k] || k) + (j.commit ? ' (коммит ' + j.commit + ')' : ' — ' + (j.note || 'без изменений')) } : { bad: true, text: j.error || 'не удалось записать в манифест' });
    } catch { setNote({ bad: true, text: 'ошибка запроса к панели' }); }
    busyRef.current = false; setBusy(false);
  };
  const keys = data ? data.keys : {};
  const changes = {}; const bad = {};
  for (const k of Object.keys(keys)) {
    const c = changeOf(keys[k], draft[k]); if (c === undefined) continue;
    changes[k] = c; const p = problem(k, keys[k], draft[k]); if (p) bad[k] = p;
  }
  const dirty = Object.keys(changes).length > 0;
  const effId = draft.identity === null ? '' : draft.identity !== undefined ? draft.identity : (keys.identity && keys.identity.value) || '';
  useEffect(() => {                                         // обёртка без AIA_INNER: смена провайдера у неё не подействует
    if (!visible || !effId) { setIdent(null); return; }
    let dead = false;
    fetch('/api/identity-check?name=' + encodeURIComponent(effId)).then(r => r.json())
      .then(j => { if (!dead) setIdent(j.error ? null : { name: effId, ok: !!j.ok, missing: j.missing || '' }); })
      .catch(() => { if (!dead) setIdent(null); });
    return () => { dead = true; };
  }, [effId, visible, idTick]);
  useEffect(() => { if (onDirty) onDirty(dirty); }, [dirty]);
  const pending = Object.keys(keys).filter(k => keys[k].when === 'restart' && keys[k].pending);
  const toRestart = [...new Set([...pending, ...saved.filter(k => keys[k])])];
  const set = (k, v) => { setDraft(d => ({ ...d, [k]: v })); setErrors(x => ({ ...x, [k]: undefined })); setNote(null); };
  const save = async () => {
    if (busyRef.current) return;
    busyRef.current = true; setBusy(true); setNote(null); setWritten([]);
    try {
      const j = await (await post('/api/action', { action: 'config', name, changes, dry: false })).json();
      const res = j.result;
      if (j.error) { setNote({ bad: true, text: j.error }); }
      else if (!res) { setNote({ bad: true, text: (j.out || 'не удалось сохранить').slice(-300) }); }
      else if (Object.keys(res.errors || {}).length) {
        const w = res.written || [];                          // a later write failed after these were stored: the form must show the stored state
        setErrors(res.errors); setWritten(w);
        setDraft(d => { const n = { ...d }; for (const k of w) delete n[k]; return n; });
        setSaved(sv => [...new Set([...sv, ...w.filter(k => keys[k] && keys[k].when === 'restart')])]);
        setNote({ bad: true, text: 'не сохранено: ' + Object.keys(res.errors).map(k => LABEL[k] || k).join(', ') });
        if (w.length) await load();
      }
      else {
        const done = Object.keys(res.applied || {});
        setDraft(d => { const n = { ...d }; for (const k of done) delete n[k]; return n; });
        setSaved(s => [...new Set([...s, ...(res.restart || [])])]); setErrors({});
        setNote({ text: 'Сохранено: ' + done.map(k => LABEL[k] || k).join(', ') + ((res.restart || []).length ? '. Часть вступит в силу после перезапуска.' : '.') });
        await load();
      }
    } catch { setNote({ bad: true, text: 'ошибка запроса к панели' }); }
    busyRef.current = false; setBusy(false);
  };
  const reset = () => { setDraft({}); setErrors({}); setNote(null); };
  const live = !!(data && data.live);
  const openRestart = async () => {
    if (modal || runRef.current) return;                     // Enter on the opener must not reopen or reset a running restart
    setModal({ dry: null, res: null, busy: false });
    try {
      const j = await (await post('/api/action', { action: live ? 'restart' : 'up', name, dry: true, ...(live ? { force: true } : {}) })).json();
      setModal(m => m && { ...m, dry: j.error ? 'команду показать не удалось: ' + j.error : (j.out || j.cmd) });
    } catch { setModal(m => m && { ...m, dry: 'ошибка запроса к панели' }); }
  };
  const doRestart = async () => {
    if (runRef.current) return;
    runRef.current = true;
    setModal(m => ({ ...m, busy: true, res: { out: 'выполняется…', rc: null } }));
    let res;
    try { res = await track((live ? 'Перезапуск «' : 'Запуск «') + name + '»', (async () => finish(await post('/api/action', { action: live ? 'restart' : 'up', name, dry: false, ...(live ? { force: true } : {}) })))()); if (res.error) res = { rc: 1, out: res.error }; }
    catch { res = { rc: 1, out: 'ошибка запроса к панели' }; }
    runRef.current = false;
    setModal(m => m && { ...m, busy: false, res });
    if (res.rc === 0) setSaved([]);
    load();
  };
  const openFix = async () => {
    if (fix || fixRef.current || !ident) return;
    const nm = ident.name;
    setFix({ name: nm, dry: null, dryRc: null, res: null, busy: false, fixed: false });
    try {
      const j = await (await post('/api/action', { action: 'identity-fix', name: nm, dry: true })).json();
      setFix(m => m && { ...m, dry: j.error ? 'показать правку не удалось: ' + j.error : (j.out || j.cmd), dryRc: j.error ? 1 : j.rc });
    } catch { setFix(m => m && { ...m, dry: 'ошибка запроса к панели', dryRc: 1 }); }
  };
  const runFix = async (action) => {                        // «Применить» и «Откатить»: тот же запрос с dry:false, ответ — под диффом
    if (fixRef.current || !fix) return;
    fixRef.current = true;
    setFix(m => ({ ...m, busy: true, res: { out: 'выполняется…', rc: null } }));
    let res;
    try { const j = await (await post('/api/action', { action, name: fix.name, dry: false })).json(); res = j.error ? { rc: 1, out: j.error } : j; }
    catch { res = { rc: 1, out: 'ошибка запроса к панели' }; }
    fixRef.current = false;
    setFix(m => m && { ...m, busy: false, res, fixed: action === 'identity-fix' && res.rc === 0, undone: action === 'identity-undo' && res.rc === 0 });
    setIdTick(t => t + 1);
  };
  const closeFix = () => setFix(null);
  const closeModal = () => setModal(null);                  // also while it runs: the job goes on and reports in the jobs bar

  // кнопки-иконки живут в липкой шапке карточки (Agent): отсюда — их доступность и действия
  const canSave = !!data && !busy && dirty && Object.keys(bad).length === 0;
  const canRun = !!data && !busy;                                          // ▶ / ⟳ всегда доступна (и без ожидающих ключей)
  if (api) api.current = { save, openRestart };
  useEffect(() => { if (onHdr) onHdr({ canSave, canRun, busy, dirty, ready: !!data }); }, [canSave, canRun, busy, dirty, !!data]);

  if (loadErr && !data) return html`<div class="card" id="cfg"><b>Конфигурация</b><div class="bad">${loadErr}</div></div>`;
  if (!data) return html`<div class="dim" id="cfg">загрузка…</div>`;
  const shown = (k, e) => draft[k] !== undefined && draft[k] !== null ? draft[k] : k === 'identity' && draft[k] === null ? '' : (k === 'tiers' ? (e.value || ['', '', '']) : e.value == null ? '' : e.value);
  const Mark = (k, e) => html`<span class="fm">${e.when === 'restart' ? html`<i class="tag badge">после перезапуска</i>` : null}${e.pending ? html`<i class="tag warn badge" title=${e.live != null ? 'сейчас: ' + norm(e.live) : ''}>ждёт перезапуска</i>` : null}
    <i class="src">${SRC[e.source] || e.source}</i></span>`;
  const Control = (k, kind, e) => {
    const v = shown(k, e), id = 'cfg-' + k, dis = draft[k] === null && k !== 'identity';
    if (k === 'tiers') return html`<span class="tiers">${[0, 1, 2].map(i => html`<label>${TIER_NAMES[i]} <input class="field" id=${id + '-' + i} type="number" min="1" max="100" disabled=${dis} value=${v[i]}
      onInput=${ev => { const n = [...(Array.isArray(draft[k]) ? draft[k] : (e.value || ['', '', '']))]; n[i] = ev.target.value; set(k, n); }} /></label>`)}</span>`;
    if (kind === 'model') return ModelInput({ id, value: v, disabled: dis, provider: draft.provider != null ? draft.provider : keys.provider.value,
      placeholder: 'не задана', onInput: x => set(k, x) });
    if (k === 'identity') {                                    // «нет» = снять учётку: при сохранении уйдёт null (движок: без обёртки)
      const opts = [...new Set([...(v ? [v] : []), ...(e.choices || [])])];
      return html`<select class="field" id=${id} value=${v} onChange=${ev => set(k, ev.target.value === '' ? null : ev.target.value)}>
        <option value="">нет</option>${opts.map(o => html`<option value=${o}>${o}</option>`)}</select>`;
    }
    if (kind === 'select') {
      const opts = [...new Set([...(v ? [v] : []), ...(e.choices || [])])];
      const pick = val => {                                        // смена провайдера: модель — последняя выбранная у него или его по умолчанию (не чужая)
        const was = k === 'provider' ? (draft.provider != null ? draft.provider : keys.provider.value) : '';
        set(k, val);
        if (k === 'provider' && val !== was) set('model', modelForProvider(val));
      };
      return html`<select class="field" id=${id} disabled=${dis} value=${v} onChange=${ev => pick(ev.target.value)}>
        ${!v ? html`<option value="">— не задано —</option>` : null}${opts.map(o => html`<option value=${o}>${o}${OPT[o] ? ' · ' + OPT[o] : ''}</option>`)}</select>`;
    }
    if (kind === 'num') return html`<input class="field" id=${id} type="number" disabled=${dis} min=${e.range ? e.range[0] : null} max=${e.range ? e.range[1] : null} value=${v} onInput=${ev => set(k, ev.target.value)} />`;
    return html`<input class="field" id=${id} type="text" disabled=${dis} value=${v} placeholder=${k === 'home' ? 'не закреплён' : k === 'args' ? 'нет' : ''} onInput=${ev => set(k, ev.target.value)} />`;
  };
  const Field = ([k, label, kind]) => {
    const e = keys[k]; if (!e) return null;
    const err = errors[k] || bad[k], clearable = !NO_CLEAR.includes(k);
    return html`<div class=${'fld' + (changes[k] !== undefined ? ' chg' : '')} id=${'f-' + k}>
      <div class="fl"><span>${label}</span>${Mark(k, e)}</div>
      <div class="fc">${Control(k, kind, e)}
        ${clearable && (e.own != null || draft[k] === null) ? html`<button class="btn inline dflt" id=${'d-' + k} onClick=${() => set(k, draft[k] === null ? undefined : null)}>${draft[k] === null ? 'отмена' : (k === 'home' || k === 'identity' ? 'снять' : 'по умолчанию')}</button>` : null}</div>
      ${k === 'identity' && ident && !ident.ok ? html`<div class="fixnote" id="idfix-note"><span class="bad">Обёртка не исполняет AIA_INNER: смена провайдера не подействует</span>
        <button class="btn inline" id="idfix-open" onClick=${openFix}>Починить обёртку…</button></div>` : null}
      ${hasManifest && AGENT_KEY(k) && e.own != null && draft[k] === undefined ? html`<div><button class="btn inline mkdef" id=${'ag-' + k} disabled=${busy} title="записать это значение в манифест агента; своё значение сессии остаётся" onClick=${() => makeDefault(k, e)}>сделать умолчанием агента</button></div>` : null}
      ${draft[k] === null ? html`<div class="dim">${k === 'identity' ? 'при сохранении учётка будет снята (запуск без обёртки)' : 'при сохранении вернётся значение по умолчанию'}</div>` : null}
      ${e.range && kind === 'num' ? html`<div class="dim">от ${e.range[0]} до ${e.range[1]}</div>` : null}
      ${e.value == null && e.detail ? html`<div class="dim">по умолчанию: ${e.detail}</div>` : e.detail ? html`<div class="dim">${e.detail}</div>` : null}
      ${err ? html`<div class="err" id=${'e-' + k}>${err}</div>` : null}</div>`;
  };
  const showErr = Object.keys(bad).length > 0;
  return html`<div id="cfg">
    ${(data.warnings || []).map(w => html`<div class="dim">⚠ ${w}</div>`)}
    ${GROUPS.map(([title, rows]) => html`<div class="card cfg-g"><b>${title}</b>${rows.map(Field)}</div>`)}
    <div class="row cfg-bar">
      <button class="btn inline" id="cfg-reset" disabled=${busy || !dirty} onClick=${reset}>Сбросить</button>
      ${dirty ? html`<span class="tag warn badge" id="cfg-dirty">есть несохранённое</span>` : null}
      ${written.length ? html`<span class="dim" id="cfg-written">записано: ${written.map(k => LABEL[k] || k).join(', ')}</span>` : null}
      ${note ? html`<span class=${note.bad ? 'bad' : 'dim'} id="cfg-note">${note.text}</span>` : null}</div>
    ${fix ? html`<${Modal} title=${'Починить обёртку «' + fix.name + '»?'} onClose=${closeFix}
      actions=${html`<button class="btn inline" id="fx-cancel" onClick=${closeFix}>${fix.res && fix.res.rc === 0 ? 'Закрыть' : 'Отмена'}</button>
        ${fix.fixed ? html`<button class="btn inline" id="fx-undo" disabled=${fix.busy} onClick=${() => runFix('identity-undo')}>Откатить</button>`
          : fix.undone ? null : html`<button id="fx-go" class="btn inline danger" disabled=${fix.busy || fix.dry == null || fix.dryRc !== 0} onClick=${() => runFix('identity-fix')}>Применить</button>`}`}>
      <div class="dim">В обёртке будет заменена одна строка — последний <code>exec claude-capped</code>; перед записью рядом ляжет копия (<code>.aia-bak-…</code>), «Откатить» вернёт её.</div>
      <pre class=${'res' + (fix.dryRc ? ' bad' : '')} id="fx-diff">${fix.dry == null ? '…' : fix.dry}</pre>
      ${fix.res ? html`<pre class=${'res' + (fix.res.rc ? ' bad' : '')} id="fx-res">${fix.res.rc === 0 ? (fix.undone ? 'Откачено\n' : 'Готово\n') : fix.res.rc ? 'Не удалось\n' : ''}${(fix.res.out || '').trim().slice(-600)}</pre>` : null}
    <//>` : null}
    ${modal ? html`<${Modal} title=${(live ? 'Перезапустить' : 'Поднять') + ' «' + name + '»?'} onClose=${closeModal}
      actions=${html`<button class="btn inline" id="m-cancel" onClick=${closeModal}>${modal.busy ? 'Скрыть (идёт в фоне)' : modal.res && modal.res.rc === 0 ? 'Закрыть' : 'Отмена'}</button>
        ${modal.res && modal.res.rc === 0 ? null : html`<button id="m-go" class="btn inline danger" disabled=${modal.busy} onClick=${doRestart}>${live ? 'Перезапустить' : 'Поднять'}</button>`}`}>
      <div>Сессия: <b class="nm">${name}</b></div>
      ${toRestart.length ? html`<div class="dim">Эти настройки вступят в силу при запуске:</div><ul class="m-list">${toRestart.map(k => html`<li><b>${LABEL[k] || k}</b>: ${keys[k].pending && keys[k].live != null ? norm(keys[k].live) + ' → ' : ''}${norm(keys[k].value) || '—'}</li>`)}</ul>` : null}
      ${live ? html`<div class="dim">Если сессия занята (идёт ход или ждёт ответа), перезапуск прервёт ход — подтверждение здесь и есть согласие.</div>` : null}
      <div class="dim">Будет выполнено:</div><pre class="res" id="m-cmd">${modal.dry == null ? '…' : modal.dry}</pre>
      ${modal.res ? html`<pre class=${'res' + (modal.res.rc ? ' bad' : '')} id="m-res">${modal.res.rc === 0 ? 'Готово\n' : modal.res.rc ? 'Не удалось\n' : ''}${(modal.res.out || '').trim().slice(-600)}</pre>` : null}
    <//>` : null}
  </div>`;
}
