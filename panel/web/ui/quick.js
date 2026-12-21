// Панель быстрого доступа (Ctrl+Alt+P): разделы, команды и агенты — фильтр, ↑/↓, Enter, Esc, клик.
// Состояние панели — только открыто/введённый фильтр; действия идут через адрес (URL = состояние).
import { html, navigate, enc, statusClass, statusLabel } from '/ui/kit.js';
import { useState, useEffect, useRef } from 'preact/hooks';
import { SCHEMES } from '/views/sessions.js';

const isHotkey = e => e.ctrlKey && e.altKey && !e.shiftKey && !e.metaKey && (e.code === 'KeyP' || (e.key && e.key.toLowerCase() === 'p'));   // Ctrl+Alt+P: Firefox keeps Ctrl+Shift+P for a private window

// сохранённая раскладка → {scheme, slots}: как layOf/применение в Sessions (старый массив — по длине, неизвестная схема — '4')
const layoutOf = v => {
  if (Array.isArray(v)) return { scheme: v.length <= 1 ? '1' : v.length == 2 ? '2h' : v.length <= 4 ? '4' : '6', slots: v };
  const slots = (v && Array.isArray(v.slots)) ? v.slots : [];
  return { scheme: v && SCHEMES[v.scheme] ? v.scheme : '4', slots };
};

export function QuickAccess({ route }) {
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState('');
  const [sel, setSel] = useState(0);
  const [tree, setTree] = useState(null);
  const [layouts, setLayouts] = useState({});
  const inputRef = useRef(null), listRef = useRef(null);

  // открытие/закрытие: глобальный Ctrl+Alt+P (и из iframe терминала — событие quick-open), Esc закрывает
  useEffect(() => {
    const h = e => { if (!isHotkey(e) || e.repeat) return; e.preventDefault(); e.stopPropagation(); setOpen(o => !o); setQ(''); setSel(0); };
    const fromTerm = () => { setOpen(true); setQ(''); setSel(0); };
    addEventListener('keydown', h, true);
    addEventListener('quick-open', fromTerm);
    return () => { removeEventListener('keydown', h, true); removeEventListener('quick-open', fromTerm); };
  }, []);
  useEffect(() => {
    if (!open) return;
    const h = e => { if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); setOpen(false); setQ(''); setSel(0); } };
    addEventListener('keydown', h, true);
    return () => removeEventListener('keydown', h, true);
  }, [open]);
  useEffect(() => {                                           // данные (дерево агентов, сохранённые раскладки) — свежие при открытии
    if (!open) return;
    let dead = false;
    fetch('/api/tree').then(r => r.json()).then(d => { if (!dead) setTree(d); }).catch(() => { });
    fetch('/api/layouts').then(r => r.json()).then(d => { if (!dead) setLayouts(d || {}); }).catch(() => { });
    setQ(''); setSel(0);
    const t = setTimeout(() => { try { inputRef.current && inputRef.current.focus(); } catch { } }, 0);
    return () => { dead = true; clearTimeout(t); };
  }, [open]);

  const close = () => { setOpen(false); setQ(''); setSel(0); };
  const run = it => { close(); try { it.run(); } catch { } };
  const onSessions = route.path === '/sessions';
  const withSessions = () => (onSessions ? { ...route.params, m: '' } : {});

  const items = [];
  // разделы панели
  items.push({ tag: 'раздел', label: 'Сессии', sub: 'слоты и агенты', kw: 'sessions сессии слоты', run: () => navigate('/sessions', withSessions()) });
  const attention = route.params.m === 'attention';
  items.push({ tag: 'раздел', label: attention ? 'Внимание — закрыть окно' : 'Внимание — открыть окно', sub: 'ждут вас, уведомления', kw: 'attention внимание', run: () => navigate(route.path, { ...route.params, m: attention ? '' : 'attention' }) });
  items.push({ tag: 'раздел', label: 'Расходы', sub: 'провайдеры и подписки', kw: 'usage расходы', run: () => navigate('/usage', {}) });
  items.push({ tag: 'раздел', label: 'Конструктор', sub: 'новый агент', kw: 'builder конструктор', run: () => navigate('/builder', {}) });
  // команды «Сессий»: zen-режим, схемы слотов, сохранённые раскладки
  const zen = onSessions && route.params.z === '1';
  items.push({ tag: 'команда', label: zen ? 'zen-режим — выйти' : 'zen-режим — войти', sub: 'только слоты, максимум места', kw: 'zen полный экран', run: () => { const p = withSessions(); if (zen) delete p.z; else p.z = '1'; navigate('/sessions', p); } });
  const sb = onSessions && route.params.sb === '1';
  items.push({ tag: 'команда', label: sb ? 'панель слева — развернуть' : 'панель слева — свернуть', sub: 'больше места слотам', kw: 'sidebar панель свернуть развернуть side', run: () => { const p = withSessions(); if (sb) delete p.sb; else p.sb = '1'; navigate('/sessions', p); } });
  Object.keys(SCHEMES).forEach(k => items.push({ tag: 'схема', label: `Схема слотов ${k} — ${SCHEMES[k].l}`, kw: `scheme слоты схема раскладка ${k}`, run: () => { const p = withSessions(); p.s = k; navigate('/sessions', p); } }));
  Object.entries(layouts).forEach(([name, v]) => { const { scheme, slots } = layoutOf(v);
    items.push({ tag: 'раскладка', label: `Раскладка «${name}»`, sub: `${scheme} · ${slots.filter(Boolean).length} слот.`, kw: `layout раскладка ${name}`, run: () => { const p = withSessions(); delete p.i; delete p.f; delete p.ct; p.s = scheme; p.o = slots.slice(0, SCHEMES[scheme].n).map(x => enc(String(x))).join(','); navigate('/sessions', p); } });
  });
  // агенты из того же дерева, что слева в «Сессиях»
  const groups = (tree && tree.groups) || [];
  groups.forEach(g => (g.items || []).forEach(i => {
    const sub = [statusLabel(i.status), g.name].filter(Boolean).join(' · ');
    items.push({ tag: 'агент', dot: statusClass(i.status), label: (i.mark ? i.mark + ' ' : '') + i.name, sub, kw: `${i.name} ${g.name || ''}`, run: () => { const p = withSessions(); p.a = enc(i.name); navigate('/sessions', p); } });
  }));

  const qn = q.trim().toLowerCase();
  const filtered = items.filter(it => !qn || (it.label + ' ' + (it.sub || '') + ' ' + (it.kw || '')).toLowerCase().includes(qn));
  const ix = Math.min(sel, Math.max(0, filtered.length - 1));
  useEffect(() => {
    if (!open) return;
    const el = listRef.current && listRef.current.querySelector('.qa-it.on');
    if (el) el.scrollIntoView({ block: 'nearest' });
  }, [ix, q, open]);

  if (!open) return null;
  const onKey = e => {
    if (e.key === 'ArrowDown') { e.preventDefault(); if (filtered.length) setSel((ix + 1) % filtered.length); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); if (filtered.length) setSel((ix - 1 + filtered.length) % filtered.length); }
    else if (e.key === 'Enter') { e.preventDefault(); if (filtered[ix]) run(filtered[ix]); }
  };
  return html`<div id="qa-bg" onClick=${close}>
    <div id="qa" role="dialog" aria-label="Быстрый доступ" onClick=${e => e.stopPropagation()}>
      <input id="qa-q" ref=${inputRef} value=${q} placeholder="Раздел, агент или команда…" onInput=${e => { setQ(e.target.value); setSel(0); }} onKeyDown=${onKey} />
      <div class="qa-list" ref=${listRef}>${filtered.map((it, k) => html`<div key=${it.tag + ':' + it.label} class=${'qa-it' + (k === ix ? ' on' : '')} onClick=${() => run(it)} onMouseEnter=${() => setSel(k)}>
        ${it.dot && html`<span class=${'dot ' + it.dot}></span>`}<span class="qa-tag badge">${it.tag}</span><span class="qa-lbl">${it.label}</span>${it.sub && html`<span class="qa-sub">${it.sub}</span>`}</div>`)}${!filtered.length && html`<div class="qa-empty">ничего не найдено</div>`}</div>
      <div class="qa-hint"><span>↑ ↓ — выбор</span><span>Enter — выполнить</span><span>Esc — закрыть</span><span>Ctrl+Alt+P — открыть/закрыть</span></div>
    </div></div>`;
}
