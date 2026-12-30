// Раздел «Сессии»: слева категории и агенты со статусами, справа слоты по схеме (и карточка агента, если открыта). Состояние (схема, слоты, свёрнутые, карточка,
// поиск q, активный слот as, период карточек d) — в адресе. Части — в views/sessions/: state (адрес и геометрия), hooks, filters (шапка), list (категории),
// card (меню строки), slot (слот и вкладки), term (терминал), meta (бейджи).
import { html, usePoll, navigate, parseHash, dec, enc, post, startDrag, clamp, useLocal } from '/ui/kit.js';
import { useState, useEffect, useRef } from 'preact/hooks';
import { SCHEMES, docTok, ovTok, readState, parseSlot, showSlot, cur, writeState, HW, layOf, pad, loadLast, LAST, DROP_DELAY_MS,
  readActive, readQuery, setQuery, setActiveSlot, replaceParams } from '/views/sessions/state.js';
import { hold } from '/views/sessions/term.js';
import { Panel } from '/views/sessions/slot.js';
import { SideTop } from '/views/sessions/filters.js';
import { AgentList } from '/views/sessions/list.js';
import { useGroups, useActions, useSlotGrid } from '/views/sessions/hooks.js';

export { SCHEMES };                                          // the quick-access palette lists the schemes

export function Sessions({ route, onTitle }) {
  const { scheme, T, slots, collapsed, info, cards, limOpen, zen, sideCollapsed, topCollapsed, card, ov } = readState(route.params);
  const toggleZen = () => { const p = { ...route.params }; if (zen) delete p.z; else p.z = '1'; navigate('/sessions', p); };
  const toggleSide = () => { const p = { ...route.params }; if (sideCollapsed) delete p.sb; else p.sb = '1'; navigate('/sessions', p); };   // состояние в адресе: ссылка/перезагрузка/F5/«назад» предсказуемы; ширина панели — в ui.sideW и не теряется
  const toggleTop = () => { const p = { ...route.params }; if (topCollapsed) delete p.st; else p.st = '1'; navigate('/sessions', p); };   // свёрнутость шапки — в адресе, как z/sb/l; пины — в ui.stPins (настройка браузера)
  useEffect(() => {                                           // Esc выходит из zen; открытые меню/модалки/карточка/поле ввода забирают Esc первыми
    if (!zen) return;
    const h = e => {
      if (e.key !== 'Escape' || e.repeat || e.defaultPrevented) return;
      const t = e.target; if (t && t.closest && t.closest('input, textarea, select')) return;
      if (document.querySelector('.menu, .cmodal-bg, .slotcard')) return;
      toggleZen();
    };
    addEventListener('keydown', h);
    return () => removeEventListener('keydown', h);
  }, [zen, route.params]);
  const { s: ps, o: po, c: pc } = route.params;
  useEffect(() => {
    if (po) { try { localStorage.setItem(LAST, JSON.stringify({ s: ps || '', o: po, c: pc || '' })); } catch { } return; }
    if (!ps && !route.params.a) { const l = loadLast(); if (l) navigate('/sessions', { s: l.s, o: l.o, c: l.c, sb: route.params.sb || '', st: route.params.st || '' }); }   // чистый адрес — вернуть прошлое; осознанно пустое (есть s) не трогаем; свёрнутость (sb, st) сохраняем
  }, [ps, po, pc]);
  const allTabs = T.flatMap(S => S.tabs);
  const tree = usePoll('/api/tree', 3000, { groups: [] });
  const active = readActive(route.params, T.length), setActive = setActiveSlot;   // the active slot is in the address: `as=` (the first one is omitted)
  const q = readQuery(route.params), ql = q.toLowerCase();                       // the search text: `q=`
  const [layouts, setLayouts] = useState({});
  const groupOps = useGroups(tree), { gd } = groupOps;
  const { toast, setToast, act } = useActions(groupOps.setGd);
  useEffect(() => { fetch('/api/layouts').then(r => r.json()).then(setLayouts); }, []);
  const saveLay = d => { setLayouts(d); post('/api/layouts', d); };
  const all = tree.groups.flatMap(g => g.items);
  const by = Object.fromEntries(all.map(i => [i.name, i]));
  const go = (sc, sl, co = collapsed, inf = info, cds = cards) => writeState(sc, sl.map(parseSlot), co, inf, cds);
  const placed = name => {                              // the slots with `name` in one of them: its own tab, else an empty slot, else instead of the active slot's current tab
    const j = T.findIndex(S => S.tabs.includes(name));
    if (j >= 0) return { T: T.map((S, k) => k === j ? { ...S, a: S.tabs.indexOf(name) } : S), t: j };
    let t = !cur(T[active]) ? active : T.findIndex(S => !S.tabs.length); if (t < 0) t = active;
    return { t, T: T.map((S, k) => k !== t ? S : !S.tabs.length ? { tabs: [name], a: 0, p: [] }
      : (S.p || []).includes(cur(S)) ? { ...S, tabs: [...S.tabs, name], a: S.tabs.length }
      : { ...S, tabs: S.tabs.map((n, m) => m === S.a ? name : n) }) };
  };
  const openCard = n => { if (!n) { go(scheme, T, collapsed, new Set(), new Set()); return; } const r = placed(n); setActive(r.t); go(scheme, r.T, collapsed, info, new Set([...cards, n])); };   // the info window lives only in a slot, with its tab; its own card, not the slot's mode
  // an address with &a=<agent> that has no tab (a link, a reload) puts the agent into a slot: the info window exists only there
  useEffect(() => { if (card && by[card]) openCard(card); }, [card, !!by[card]]);
  const toggleMode = idx => { const i2 = new Set(info); i2.has(idx) ? i2.delete(idx) : i2.add(idx); go(scheme, T, collapsed, i2); };
  const tabInfo = (idx, k) => {                                // the tab's own info window (the slot's switch is not touched)
    if (info.has(idx)) { const i2 = new Set(info); i2.delete(idx); go(scheme, T, collapsed, i2); return; }
    const n = T[idx].tabs[k]; const c2 = new Set(cards); const on = !c2.has(n); on ? c2.add(n) : c2.delete(n);
    go(scheme, on ? T.map((x, j) => j === idx ? { ...x, a: k } : x) : T, collapsed, info, c2);
  };
  const closeInfo = idx => { const n = cur(T[idx]); const i2 = new Set(info); i2.delete(idx); const c2 = new Set(cards); c2.delete(n); go(scheme, T, collapsed, i2, c2); };
  const place = name => {                               // клик по агенту: уже во вкладке — показать; иначе в пустой слот, иначе вместо текущей вкладки активного слота
    const j = T.findIndex(S => S.tabs.includes(name));
    if (j >= 0) { setActive(j); go(scheme, T.map((S, k) => k === j ? { ...S, a: S.tabs.indexOf(name) } : S)); return; }
    let t = !cur(T[active]) ? active : T.findIndex(S => !S.tabs.length); if (t < 0) t = active;
    go(scheme, T.map((S, k) => k !== t ? S : !S.tabs.length ? { tabs: [name], a: 0, p: [] }
      : (S.p || []).includes(cur(S)) ? { ...S, tabs: [...S.tabs, name], a: S.tabs.length }          // активная вкладка закреплена — агент встаёт последней, закреплённая остаётся
      : { ...S, tabs: S.tabs.map((n, m) => m === S.a ? name : n) })); setActive(t);
  };
  // адрес с &doc=<путь> (ссылка от агента или из чата): документ становится вкладкой слота, doc= уходит в o= — F5 и пересылка работают
  const docLink = route.params.doc ? dec(route.params.doc) : '';
  useEffect(() => { if (docLink) place(docTok(docLink)); }, [docLink]);
  // файл поверх терминала (ov= в адресе): клик по пути/ссылке в терминале открывает оверлей в этом слоте (запись в историю —
  // браузерное «назад» тоже закрывает); относительные ссылки идут внутри оверлея (replace — без роста истории); Esc/«Назад» — closeOv.
  const closeOv = () => replaceParams({ ov: '' });
  const navOv = patch => { if (ov) replaceParams({ ov: enc(ovTok({ ...ov, ...patch })) }); };
  const openOv = (idx, path, line = 0) => {
    const agent = cur(T[idx] || { tabs: [] }); if (!agent) return;
    setActive(idx);
    navigate('/sessions', { ...parseHash().params, ov: enc(ovTok({ slot: idx, agent, path, line: line || 0, src: line ? 1 : 0 })) });
  };
  // На слот — новая вкладка справа; на вкладку — рядом с ней (до/после); из другого слота — переезжает.
  // Перенос применяется с паузой: браузер сперва доводит drag-and-drop до конца, и только потом пересоздаются терминалы (зависание Firefox при переносе).
  const dropTab = (idx, name, near = null, after = false) => { setTimeout(() => applyDrop(idx, name, near, after), DROP_DELAY_MS); };
  const applyDrop = (idx, name, near, after) => {
    const { scheme, T } = readState(parseHash().params);          // состояние на момент применения, не на момент броска
    if (T.some((S, k) => k !== idx && S.tabs.includes(name))) hold(name);   // из другого слота: терминал в новом слоте откроется после закрытия старого
    go(scheme, T.map((S, k) => {
      const t = S.tabs.filter(n => n !== name), p0 = S.p || [];
      if (k !== idx) return { tabs: t, a: Math.min(S.a, Math.max(0, t.length - 1)), p: p0.filter(n => t.includes(n)) };
      let at = near ? t.indexOf(near) + (after ? 1 : 0) : t.length; if (at < 0) at = t.length;
      t.splice(at, 0, name); return { tabs: t, a: at, p: p0.filter(n => t.includes(n) && (n !== name || S.tabs.includes(name))) };
    })); setActive(idx);
  };
  // Кнопка «+» на панели слота: агент вкладкой в этом слоте — уже вкладка здесь, то выбрать её; иначе как бросок в слот.
  const addToSlot = (idx, name) => {
    if (!name) return;
    if (T[idx].tabs.includes(name)) { setActive(idx); go(scheme, T.map((S, k) => k === idx ? { ...S, a: S.tabs.indexOf(name) } : S)); return; }
    applyDrop(idx, name);
  };
  // закреплённую вкладку крестиком не закрыть — сперва открепить
  const closeTab = (idx, m) => (T[idx].p || []).includes(T[idx].tabs[m]) ? null : go(scheme, T.map((S, k) => { if (k !== idx) return S; const t = S.tabs.filter((_, q) => q !== m); return { tabs: t, a: Math.min(m < S.a ? S.a - 1 : S.a, Math.max(0, t.length - 1)), p: (S.p || []).filter(n => t.includes(n)) }; }));
  const setScheme = id => go(id, T.filter(S => S.tabs.length).slice(0, SCHEMES[id].n));
  const same = n => { const v = layOf(layouts[n]); return v.scheme === scheme && pad(v.slots, T.length) === pad(T, T.length); };
  const S = SCHEMES[scheme];
  const presetName = Object.keys(layouts).find(same) || '';
  const titleText = presetName || (slots.filter(x => x).length ? slots.filter(x => x).slice(0, 3).join(', ') : '');
  useEffect(() => { if (onTitle) onTitle(titleText); return () => onTitle && onTitle(''); }, [titleText]);
  const [sideW, setSideW] = useLocal('ui.sideW', 300);
  const mainRef = useRef(null);
  const { cf, rf, bd, pos, span, off, dragBorder } = useSlotGrid(scheme, S, mainRef);

  return html`<div id="side" class=${zen ? 'zen-hide' : sideCollapsed ? 'side-collapsed' : ''} style=${'width:' + sideW + 'px'}>
      ${sideCollapsed && html`<button id="side-on" class="sidetoggle" title="развернуть панель агентов (категории, схемы, раскладки, провайдеры)" onClick=${toggleSide}>»</button>`}
      <${SideTop} route=${route} scheme=${scheme} T=${T} allTabs=${allTabs} layouts=${layouts} same=${same} saveLay=${saveLay} go=${go} setScheme=${setScheme}
        zen=${zen} sideCollapsed=${sideCollapsed} topCollapsed=${topCollapsed} toggleZen=${toggleZen} toggleSide=${toggleSide} toggleTop=${toggleTop}
        toast=${toast} setToast=${setToast} q=${q} onQuery=${setQuery} />
      <${AgentList} tree=${tree} gd=${gd} ql=${ql} collapsed=${collapsed} allTabs=${allTabs} T=${T} ops=${groupOps}
        onCollapse=${c => go(scheme, T, c)} act=${act} openCard=${openCard} place=${place} closeTab=${closeTab} /></div>
    <div class=${'gutter' + (zen ? ' zen-hide' : '') + (sideCollapsed ? ' side-hide' : '')} title="потяните, чтобы изменить ширину списка" onPointerDown=${e => { const w0 = sideW; startDrag(e, dx => setSideW(clamp(w0 + dx, 200, 560))); }}></div>
    <div id="workarea"><div id="main" ref=${mainRef} style=${`grid-template-areas:${S.t};grid-template-columns:${cf.map(f => `minmax(0,${f}fr)`).join(' ')};grid-template-rows:${rf.map(f => `minmax(0,${f}fr)`).join(' ')}`}>
      ${T.map((S, idx) => html`<${Panel} key=${idx} idx=${idx} S=${S} by=${by} act=${act} agents=${all} scheme=${scheme} active=${idx === active} onActive=${() => setActive(idx)}
        onTab=${m => { go(scheme, T.map((x, k) => k === idx ? { ...x, a: m } : x)); if (ov && ov.slot === idx) closeOv(); }} onCloseTab=${m => closeTab(idx, m)} onPin=${n => go(scheme, T.map((x, k) => { if (k !== idx) return x; const p = x.p || []; return { ...x, p: p.includes(n) ? p.filter(q => q !== n) : [...p, n] }; }))}
        ov=${ov && ov.slot === idx && ov.agent === cur(T[idx]) ? ov : null} onOpenOv=${(p, l) => openOv(idx, p, l)} onCloseOv=${closeOv} onNavOv=${navOv}
        onInfoMode=${() => toggleMode(idx)} onTabInfo=${k => tabInfo(idx, k)} onCloseInfo=${() => closeInfo(idx)}
        infoOpen=${info.has(idx) || cards.has(cur(T[idx]))} infoMode=${info.has(idx)} cards=${cards}
        onDrop=${(n, near, after) => dropTab(idx, n, near, after)} onAdd=${n => addToSlot(idx, n)} />`)}
      ${bd.cols.map(b => html`<div key=${'c' + b.k + '_' + b.from} class="bgrip c" style=${`left:calc(${pos(cf, b.k)});top:calc(${off(rf, b.from)});height:calc(${span(rf, b.from, b.to)});width:${HW}px`} onPointerDown=${dragBorder('c', b.k)}></div>`)}
      ${bd.rows.map(b => html`<div key=${'r' + b.k + '_' + b.from} class="bgrip r" style=${`top:calc(${pos(rf, b.k)});left:calc(${off(cf, b.from)});width:calc(${span(cf, b.from, b.to)});height:${HW}px`} onPointerDown=${dragBorder('r', b.k)}></div>`)}</div>
</div><button id="zen-exit" class=${zen ? 'on' : ''} title=${zen ? 'выйти из zen-режима (Esc)' : 'zen-режим: только слоты, максимум места рабочим окнам (выход — Esc)'} onClick=${toggleZen}>⛶ ${zen ? 'выйти из zen' : 'zen'}</button>`;
}
