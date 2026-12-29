// The sticky head of the side panel: collapse/zen buttons, layouts, provider limits, the global inbox mode, the pins menu and the search field.
import { html, watchTopics, navigate, post, useLocal, clamp, Chev } from '/ui/kit.js';
import { useState, useEffect, useRef, useLayoutEffect } from 'preact/hooks';
import { LimitRow } from '/ui/limits.js';
import { SCHEMES, showSlot, layOf } from '/views/sessions/state.js';
import { NewAgent } from '/views/sessions/newagent.js';
import { dialogAlert, dialogConfirm, dialogPrompt } from '/ui/dialog.js';

// Глобальный режим ящика ai-most (`/api/session-mode`): одно значение на все роли, личные режимы ролей не трогаются;
// off — глобальный режим не установлен (файл .global-mode удаляется).
const GM_VALUES = ['off', 'cli', 'auto', 'chat'];
const GM_TEXT = { off: 'глобальный режим не установлен', cli: 'все в cli, живые фоновые остаются в чате', auto: 'у каждой роли свой режим', chat: 'все сессии в чате' };
const GM_TIP = { off: 'не устанавливать глобальный режим: файл .global-mode удаляется, каждая роль ведёт себя по своему файлу режима', cli: 'все роли в cli: сессии ждут /inbox; живые фоновые сессии остаются в чате', auto: 'записать auto: каждая роль ведёт себя по своему файлу режима', chat: 'все роли в чате: ящик будит сессию и отдаёт события посреди хода, вопросы в чат' };

// Кусочки шапки #sidetop, которые можно запинить: в свёрнутом виде (st=1) видны запиненные. Список — в localStorage ui.stPins (настройка браузера, как ui.sideW), не в адресе.
const ST_PIECES = [['side', 'свернуть панель'], ['zen', 'zen-режим'], ['schemes', 'схемы слотов'], ['lim', 'Провайдеры'], ['gm', 'Режим ящика']];

// `go(scheme, slots)` writes the layout into the address; `q`/`onQuery` — the search text (in the address, `q=`).
export function SideTop({ route, scheme, T, allTabs, layouts, same, saveLay, go, setScheme, zen, sideCollapsed, topCollapsed, toggleZen, toggleSide, toggleTop, toast, setToast, q, onQuery }) {
  const limOpen = route.params.l === '1';
  const [limData, setLimData] = useState(null);              // лимиты подписок: опрашиваются, пока блок открыт (l=1)
  const toggleLimits = () => { const p = { ...route.params }; if (limOpen) delete p.l; else p.l = '1'; navigate('/sessions', p); };
  useEffect(() => {
    if (!limOpen) return;
    let dead = false;
    const go = async () => { if (document.hidden) return; try { const r = await fetch('/api/limits'); if (!dead && r.ok) setLimData(await r.json()); } catch { } };
    go(); const t = setInterval(go, 60000); const off = watchTopics(['limits'], go); return () => { dead = true; clearInterval(t); off(); };
  }, [limOpen]);
  const [gm, setGm] = useState(null);                        // глобальный режим ящика: {ok, value, at, since, error}
  useEffect(() => {
    let dead = false;
    const go = async () => { if (document.hidden) return; try { const r = await fetch('/api/session-mode'); if (!dead && r.ok) setGm(await r.json()); } catch { } };
    go(); const t = setInterval(go, 15000); const off = watchTopics(['mode'], go); return () => { dead = true; clearInterval(t); off(); };
  }, []);
  const setGlobalMode = async v => {
    if (gm && gm.value === v) return;
    const r = await post('/api/session-mode', { value: v });
    const d = await r.json().catch(() => ({}));
    if (d.state) setGm(d.state);
    if (!r.ok || d.rc) {
      setToast({ text: 'Режим ящика не изменён: ' + ((!r.ok ? d.error : d.out) || r.status), bad: true });
    } else {
      const st = d.state || {};
      setToast({ text: `Режим ящика: ${v} — ${GM_TEXT[v]}${v !== 'auto' && v !== 'off' && st.since ? ' (с ' + st.since + ')' : ''}` });
    }
    setTimeout(() => setToast(t => (t && !t.wait ? null : t)), 25000);
  };
  const [layOpen, setLayOpen] = useLocal('ui.layOpen', false);
  const [stPins, setStPins] = useLocal('ui.stPins', []);            // запиненные кусочки шапки: настройка браузера (как ui.sideW), не адрес — ссылка не несёт чужую кураторку
  const togglePin = id => setStPins(a => a.includes(id) ? a.filter(x => x !== id) : [...a, id]);
  const [pinsOpen, setPinsOpen] = useState(false);                  // меню ⋯: что видно в свёрнутом виде шапки
  const pinsBtnRef = useRef(null), pinsMenuRef = useRef(null); const [pinsPos, setPinsPos] = useState(null);
  useEffect(() => {
    if (!pinsOpen) { setPinsPos(null); return; }
    const f = () => setPinsOpen(false);
    const out = e => { if ((pinsMenuRef.current && pinsMenuRef.current.contains(e.target)) || (pinsBtnRef.current && pinsBtnRef.current.contains(e.target))) return; setPinsOpen(false); };
    const esc = e => { if (e.key === 'Escape') setPinsOpen(false); };
    document.addEventListener('pointerdown', out, true); addEventListener('blur', f); addEventListener('resize', f); addEventListener('keydown', esc);
    return () => { document.removeEventListener('pointerdown', out, true); removeEventListener('blur', f); removeEventListener('resize', f); removeEventListener('keydown', esc); };
  }, [pinsOpen]);
  useLayoutEffect(() => {
    if (!pinsOpen || !pinsBtnRef.current || !pinsMenuRef.current) return;
    const r = pinsBtnRef.current.getBoundingClientRect(), w = pinsMenuRef.current.offsetWidth, h = pinsMenuRef.current.offsetHeight, M = 8;
    let top = r.bottom + 4; if (top + h > innerHeight - M) top = r.top - h - 4;
    setPinsPos({ left: clamp(r.right - w, M, Math.max(M, innerWidth - w - M)), top: clamp(top, M, Math.max(M, innerHeight - h - M)) });
  }, [pinsOpen]);
  const openLim = () => { const p = { ...route.params, l: '1' }; delete p.st; navigate('/sessions', p); };   // запиненный «Провайдеры» в свёрнутом виде: раскрыть шапку и лимиты
  const expandTop = () => { const p = { ...route.params }; delete p.st; navigate('/sessions', p); };
  const schemeChips = html`<div id="schemes">${Object.keys(SCHEMES).map(k => html`<span class=${'sc' + (k === scheme ? ' on' : '')} title=${'схема ' + k} onClick=${() => setScheme(k)}>${SCHEMES[k].l}</span>`)}</div>`;
  const pinMenu = pinsOpen && html`<div class="menu pinmenu" ref=${pinsMenuRef} style=${pinsPos ? `left:${pinsPos.left}px;top:${pinsPos.top}px` : 'visibility:hidden;left:0;top:0'} onClick=${e => e.stopPropagation()}>
    <div class="lbl">видно в свёрнутом виде</div>
    ${ST_PIECES.map(([id, l]) => html`<div class="menu-it" key=${id} onClick=${() => togglePin(id)}>${stPins.includes(id) ? '☑' : '☐'} ${l}</div>`)}</div>`;
  return html`<div id="sidetop" class=${topCollapsed ? 'top-collapsed' : ''}>
      <div id="stbar">
      ${topCollapsed ? html`<button id="top-on" class="sidetoggle" title="развернуть шапку панели — раскладки, провайдеры, режим ящика, поиск" onClick=${toggleTop}><${Chev} open=${true} /></button>` : html`<button id="side-off" class="sidetoggle" title="свернуть панель агентов — слоты займут всё место" onClick=${toggleSide}>«</button>`}
      <button id="pins-btn" class="sidetoggle" ref=${pinsBtnRef} title="что видно в свёрнутом виде шапки — закрепите нужные кусочки (сохраняется в браузере)" onClick=${e => { e.stopPropagation(); setPinsOpen(o => !o); }}>⋯</button>
      ${topCollapsed ? html`${stPins.includes('side') && html`<button class="sidetoggle" title="свернуть панель агентов — слоты займут всё место" onClick=${toggleSide}>«</button>`}${stPins.includes('zen') && html`<button class="sidetoggle" title="zen-режим: только слоты, максимум места рабочим окнам (выход — Esc)" onClick=${toggleZen}>⛶</button>`}${stPins.includes('schemes') && schemeChips}${stPins.includes('lim') && html`<button class="sidetoggle" title="провайдеры: лимиты подписок — раскрыть шапку с лимитами" onClick=${openLim}><${Chev} /> Провайдеры</button>`}${stPins.includes('gm') && html`<button class="sidetoggle" title="режим ящика — раскрыть шапку" onClick=${expandTop}>✉ Режим ящика</button>`}` : html`<button id="zen-on" class="sidetoggle" title="zen-режим: только слоты, максимум места рабочим окнам (выход — Esc)" onClick=${toggleZen}>⛶ zen</button>`}
      </div>
      ${topCollapsed ? null : html`<div id="lay">
        <div class="lay-h" onClick=${() => setLayOpen(!layOpen)} title="схемы слотов и сохранённые раскладки"><${Chev} open=${layOpen} /> Раскладки <small class="dim">${Object.keys(layouts).length}${Object.keys(layouts).find(same) ? ' · ' + Object.keys(layouts).find(same) : ''}</small></div>
        ${layOpen && html`<div class="lay-l">${schemeChips}${Object.keys(layouts).map(n => { const v = layOf(layouts[n]); return html`<div class=${'lay-i' + (same(n) ? ' on' : '')} title=${v.scheme + ': ' + v.slots.filter(x => x).join(' | ')}
            onClick=${() => { const sc = SCHEMES[v.scheme] ? v.scheme : '4'; go(sc, v.slots.slice(0, SCHEMES[sc].n)); }}><span class="nm">${n}</span>
            <span class="lay-a" title="заменить текущими слотами" onClick=${async e => { e.stopPropagation(); if (!allTabs.length) return dialogAlert('Сначала поставьте сессии в слоты'); if (await dialogConfirm(`Заменить раскладку «${n}» текущими слотами?`, { title: 'Заменить раскладку', ok: 'Заменить' })) saveLay({ ...layouts, [n]: { scheme, slots: T.map(showSlot) } }); }}>⟳</span>
            <span class="lay-a" title="переименовать" onClick=${async e => { e.stopPropagation(); const m = ((await dialogPrompt('Новое название раскладки', n)) || '').trim(); if (!m || m === n) return; if (layouts[m] && !await dialogConfirm(`Раскладка «${m}» есть — заменить?`, { title: 'Раскладка есть', ok: 'Заменить' })) return; const d = {}; for (const k of Object.keys(layouts)) { if (k === n) d[m] = layouts[n]; else if (k !== m) d[k] = layouts[k]; } saveLay(d); }}>✎</span>
            <span class="lay-a" title="удалить" onClick=${async e => { e.stopPropagation(); if (await dialogConfirm(`Удалить раскладку «${n}»?`, { title: 'Удалить раскладку', ok: 'Удалить', danger: true })) { const d = { ...layouts }; delete d[n]; saveLay(d); } }}>✕</span></div>`; })}
          ${!Object.keys(layouts).length && html`<div class="dim lay-e">пока нет сохранённых</div>`}
          <div class="lay-i add" onClick=${async () => { if (!allTabs.length) return dialogAlert('Сначала поставьте сессии в слоты'); const n = ((await dialogPrompt('Название раскладки')) || '').trim(); if (!n) return; if (layouts[n] && !await dialogConfirm(`Раскладка «${n}» есть — заменить?`, { title: 'Раскладка есть', ok: 'Заменить' })) return; saveLay({ ...layouts, [n]: { scheme, slots: T.map(showSlot) } }); }}>+ сохранить текущую</div></div>`}</div>
      <div id="lim">
        <div class="lay-h" id="lim-h" onClick=${toggleLimits} title="провайдеры: лимиты подписок (окна, сброс, баланс) — слой aia limits"><${Chev} open=${limOpen} /> Провайдеры <small class="dim">${((limData && limData.subscriptions) || []).length || ''}</small></div>
        ${limOpen && html`<div class="lay-l lim-l">${!limData ? html`<div class="dim lay-e">загрузка…</div>` : limData.error ? html`<div class="dim lay-e">ошибка: ${limData.error}</div>` : !(limData.subscriptions || []).length ? html`<div class="dim lay-e">подписок нет</div>` : limData.subscriptions.map(r => html`<${LimitRow} key=${r.alias} r=${r} />`)}</div>`}
      </div>
      <div id="gm" title="глобальный режим ящика ai-most: одно значение на все роли; личные режимы ролей не меняются; off снимает глобальный режим">
        <span class="gm-h">Режим ящика</span>
        ${GM_VALUES.map(v => html`<span key=${v} class=${'gm-v' + (gm && gm.value === v ? ' on' : '')} title=${GM_TIP[v]} onClick=${() => setGlobalMode(v)}>${v}</span>`)}
        ${gm && gm.value && gm.value !== 'auto' && gm.value !== 'off' && gm.since ? html`<small class="dim">с ${gm.since}</small>` : null}
        ${gm && gm.ok === false ? html`<small class="dim gm-err" title=${gm.error || ''}>недоступно</small>` : null}
      </div>
      ${toast && html`<div class=${'toast' + (toast.bad ? ' bad' : '')} onClick=${() => !toast.wait && setToast(null)}>${toast.text}</div>`}`}
      <div id="newag-row"><button class="btn inline" id="newag-open" title="завести нового агента: папка с манифестом (то же, что aia agent new)" onClick=${() => { const p = { ...route.params }; p.nw = '1'; navigate('/sessions', p); }}>+ Новый агент</button></div>
      ${route.params.nw === '1' ? html`<${NewAgent} route=${route} />` : null}
      <input id="q" class="field" placeholder="поиск по имени" value=${q} onInput=${e => onQuery(e.target.value)} />
      ${pinMenu}
      </div>`;
}
