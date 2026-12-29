// Hooks of the Sessions page: categories (their edits and order), actions with the toast, the slot grid and its draggable borders.
import { post, useLocal, startDrag, clamp, watchTopics } from '/ui/kit.js';
import { useState, useEffect } from 'preact/hooks';
import { runAction } from '/ui/actions.js';
import { dialogAlert, dialogConfirm, dialogPrompt } from '/ui/dialog.js';
import * as G from '/views/sessions/groupops.js';
import { gridOf, boundaries, PAD, GAP, HW } from '/views/sessions/state.js';

// Categories: {order, assign, rank, rev} — free labels of the panel, not multiplexer sessions; `tree` gives the order on screen.
export function useGroups(tree) {
  const [gd, setGd] = useState(null);                       // категории: {order, assign, rank, rev} — что сервер отдал последним
  useEffect(() => {
    let dead = false;
    const read = () => fetch('/api/groups').then(r => r.ok ? r.json() : null).then(d => { if (d && !dead) setGd(d); }).catch(() => { });
    read();
    const off = watchTopics(['tree'], read);                // другая вкладка или скрипт изменили категории — страница следует за сервером
    return () => { dead = true; off(); };
  }, []);
  // Каждое изменение — функция от категорий, которые у сервера сейчас, а не от копии этой вкладки: их могла изменить
  // другая вкладка, скрипт или API. Сервер сверяет rev и отвечает 409 на устаревшее сохранение — тогда изменение
  // применяется заново к тому, что он вернул.
  const saveGroups = async change => {
    for (let attempt = 0; attempt < 3; attempt++) {
      const cur = await fetch('/api/groups').then(r => r.json());
      const next = change(cur);
      if (!next) return;
      const r = await post('/api/groups', { order: next.order, assign: next.assign, rank: next.rank, rev: cur.rev });
      if (r.ok) { setGd(next); return; }
      if (r.status === 409) continue;
      await dialogAlert('Категории не сохранены: ' + ((await r.json().catch(() => ({}))).error || r.status)); return;
    }
    await dialogAlert('Категории не сохранены: их меняют прямо сейчас — повторите');
  };
  const addGroup = async () => { const n = ((await dialogPrompt('Название новой категории')) || '').trim(); if (!n) return; saveGroups(gd => { if (gd.order.includes(n)) { dialogAlert('Такая категория уже есть'); return null; } return G.addGroup(gd, n); }); };
  const renameGroup = async old => {
    const n = ((await dialogPrompt('Новое название категории', old)) || '').trim(); if (!n || n === old) return;
    saveGroups(gd => { if (gd.order.includes(n)) { dialogAlert('Такая категория уже есть'); return null; } return G.renameGroup(gd, old, n); });
  };
  const deleteGroup = async g => {
    if (!await dialogConfirm(`Удалить категорию «${g}»? Агенты останутся живыми — перейдут в «Без категории».`, { title: 'Удалить категорию', ok: 'Удалить', danger: true })) return;
    saveGroups(gd => G.deleteGroup(gd, g));
  };
  // Куда поставить агента: категория g ('' — «Без категории») и место — перед агентом `before` (null — в конец категории).
  const moveAgent = (agent, g, before = null) => saveGroups(gd => G.moveAgent(gd, tree.groups.flatMap(x => x.items.map(i => i.name)), agent, g, before));
  const moveGroup = (g, dir) => saveGroups(gd => G.moveGroup(gd, g, dir));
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
