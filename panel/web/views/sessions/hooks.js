// Hooks of the Sessions page: categories (their edits and order), actions with the toast, the slot grid and its draggable borders.
import { post, useLocal, startDrag, clamp } from '/ui/kit.js';
import { useState, useEffect } from 'preact/hooks';
import { runAction } from '/ui/actions.js';
import { keepHidden } from '/views/sessions/rank.js';
import { gridOf, boundaries, PAD, GAP, HW } from '/views/sessions/state.js';

// The same names the server takes (collectors/groups.py AGENT): a remote card is `name@node`, so «@» must pass, or its place is lost on every drag.
const AGENT_NAME = /^[A-Za-z0-9._@-]{1,110}$/;

// Categories: {order, assign, rank} — free labels of the panel, not multiplexer sessions; `tree` gives the order on screen.
export function useGroups(tree) {
  const [gd, setGd] = useState(null);                       // категории: {order, assign} — свободные метки, не сессии мультиплексора
  useEffect(() => { fetch('/api/groups').then(r => r.json()).then(setGd); }, []);
  const saveGroups = async d => {
    const r = await post('/api/groups', d);
    if (!r.ok) { alert('Категории не сохранены: ' + ((await r.json().catch(() => ({}))).error || r.status)); return; }
    setGd(d);
  };
  const addGroup = () => { const n = (prompt('Название новой категории') || '').trim(); if (!n) return; if (gd.order.includes(n)) return alert('Такая категория уже есть'); saveGroups({ ...gd, order: [...gd.order, n] }); };
  const renameGroup = old => {
    const n = (prompt('Новое название категории', old) || '').trim(); if (!n || n === old) return; if (gd.order.includes(n)) return alert('Такая категория уже есть');
    saveGroups({ order: gd.order.map(g => g === old ? n : g), assign: Object.fromEntries(Object.entries(gd.assign).map(([a, g]) => [a, g === old ? n : g])) });
  };
  const deleteGroup = g => {
    if (!confirm(`Удалить категорию «${g}»? Агенты останутся живыми — перейдут в «Без категории».`)) return;
    saveGroups({ order: gd.order.filter(x => x !== g), assign: Object.fromEntries(Object.entries(gd.assign).filter(([, x]) => x !== g)) });
  };
  // Куда поставить агента: категория g ('' — «Без категории») и место — перед агентом `before` (null — в конец категории).
  const moveAgent = (agent, g, before = null) => {
    const assign = { ...gd.assign }; if (g) assign[agent] = g; else delete assign[agent];
    const cat = n => assign[n] && gd.order.includes(assign[n]) ? assign[n] : '';
    const names = tree.groups.flatMap(x => x.items.map(i => i.name)).filter(n => n !== agent && AGENT_NAME.test(n));   // вкладки вроде «Tab #1» — не агенты, сервер их не примет; порядок, который сейчас на экране
    let at = before && before !== agent ? names.indexOf(before) : -1;
    if (at < 0) { at = names.length; for (let k = 0; k < names.length; k++) if (cat(names[k]) === g) at = k + 1; }   // в конец своей категории
    if (at >= names.length && !names.some(n => cat(n) === g)) at = names.length;
    names.splice(at, 0, agent);
    saveGroups({ order: gd.order, assign, rank: keepHidden(names, gd.rank) });   // names not on screen now (a slow/down remote node) keep their place
  };
  const moveGroup = (g, dir) => { const o = gd.order.slice(), i = o.indexOf(g), j = i + dir; if (j < 0 || j >= o.length) return; [o[i], o[j]] = [o[j], o[i]]; saveGroups({ ...gd, order: o }); };
  return { gd, setGd, saveGroups, addGroup, renameGroup, deleteGroup, moveAgent, moveGroup };
}

// The result of the last action (a toast) and `act` — an action on an agent with its confirmation; `setGd` refreshes the categories after «forget».
export function useActions(setGd) {
  const [toast, setToast] = useState(null);                  // результат последнего действия
  const act = async (action, name, label, provider = '', ask = true) => {
    const r = await runAction(action, name, { label, provider, ask, onStart: () => setToast({ text: `${label} «${name}»…`, wait: true }) });
    if (r === null) { setToast(null); return null; }
    if (action === 'forget' && !r.rc) fetch('/api/groups').then(x => x.json()).then(setGd).catch(() => { });   // свои копии категорий без забытого
    setToast({ text: `${label} «${name}»: ${r.rc ? 'не удалось' : 'готово'}\n${(r.out || '').trim().slice(-500)}`, bad: !!r.rc });
    setTimeout(() => setToast(t => (t && !t.wait ? null : t)), 25000);
    return r;
  };
  return { toast, setToast, act };
}

// The geometry of the slot grid: fractions of the columns/rows (a browser setting `ui.fr.<scheme>`), borders to drag, grips' CSS.
export function useSlotGrid(scheme, S, mainRef) {
  const grid = gridOf(S.t), nC = grid[0].length, nR = grid.length, bd = boundaries(grid);
  const [fr, setFr] = useLocal('ui.fr.' + scheme, null);
  const cf = fr && fr.c && fr.c.length === nC ? fr.c : Array(nC).fill(1), rf = fr && fr.r && fr.r.length === nR ? fr.r : Array(nR).fill(1);
  const sum = a => a.reduce((x, y) => x + y, 0);
  const dragBorder = (axis, k) => e => {                        // axis 'c' — граница между столбцами k и k+1, 'r' — между строками
    const el = mainRef.current; const base = axis === 'c' ? cf.slice() : rf.slice(); const n = base.length;
    const avail = (axis === 'c' ? el.clientWidth : el.clientHeight) - 2 * PAD - (n - 1) * GAP, tot = sum(base);
    startDrag(e, (dx, dy) => {
      const d = ((axis === 'c' ? dx : dy) / avail) * tot, a = clamp(base[k] + d, 0.2, base[k] + base[k + 1] - 0.2);
      const nb = base.slice(); nb[k] = a; nb[k + 1] = base[k] + base[k + 1] - a;
      setFr(axis === 'c' ? { c: nb, r: rf } : { c: cf, r: nb });
    });
  };
  const pos = (arr, k) => `(${sum(arr.slice(0, k + 1))}/${sum(arr)})*(100% - ${2 * PAD + (arr.length - 1) * GAP}px) + ${PAD + k * GAP + GAP / 2 - HW / 2}px`;
  const span = (arr, a, b) => `(${sum(arr.slice(a, b))}/${sum(arr)})*(100% - ${2 * PAD + (arr.length - 1) * GAP}px) + ${(b - a - 1) * GAP}px`;
  const off = (arr, a) => `(${sum(arr.slice(0, a))}/${sum(arr)})*(100% - ${2 * PAD + (arr.length - 1) * GAP}px) + ${PAD + a * GAP}px`;
  return { cf, rf, bd, pos, span, off, dragBorder };
}
