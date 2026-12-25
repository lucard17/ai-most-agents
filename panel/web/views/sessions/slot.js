// A slot of the page: the tab strip (drag-and-drop, pins, the «+» menu, the info switch), a document tab, the terminal and the info window.
import { html, enc, clamp, statusClass, statusLabel } from '/ui/kit.js';
import { useState, useEffect, useRef, useLayoutEffect } from 'preact/hooks';
import { Agent } from '/views/agent.js';
import { md } from '/ui/md.js';
import { SCHEMES, docTok, isDoc, docPathOf, docLabel, cur } from '/views/sessions/state.js';
import { TAB_FIELDS, setTabPref, useTabPrefs, Meta, InboxMode, tip } from '/views/sessions/meta.js';
import { Term } from '/views/sessions/term.js';

// Пока тащат агента, iframe с терминалом не должен перехватывать события мыши — иначе в занятый слот не бросить (class dragging → pointer-events:none, style.css)
// страховка: во время перетаскивания мышь не двигается (события mousemove нет) — значит, если класс остался, он «залип» и слой броска закрывает терминал
addEventListener('mousemove', () => document.body.classList.remove('dragging'), true);
for (const ev of ['dragend', 'drop']) addEventListener(ev, () => document.body.classList.remove('dragging'), true);

// Полоска вкладок слота: колесо мыши прокручивает её по горизонтали, а активная вкладка всегда видна (полоска доводится до неё).
const wheelTabs = e => { const el = e.currentTarget; if (!el || el.scrollWidth <= el.clientWidth) return; const d = Math.abs(e.deltaY) > Math.abs(e.deltaX) ? e.deltaY : e.deltaX; if (!d) return; e.preventDefault(); el.scrollLeft += d; };
function scrollActiveTabIntoView(tr) {
  const t = tr && tr.querySelector('.tab.on'); if (!t) return;
  const b = tr.getBoundingClientRect(), r = t.getBoundingClientRect();
  const left = r.left < b.left ? tr.scrollLeft + r.left - b.left : r.right > b.right ? tr.scrollLeft + r.right - b.right : null;
  if (left != null) tr.scrollTo({ left, behavior: 'smooth' });
}

// Вкладка документа: содержимое из GET /api/doc (md — рендером, иной текст/код — моноширинно), ↻ и опросы при показе;
// ссылки на соседние md открывают документ новой вкладкой этого слота (data-doc → onOpenDoc).
function DocTab({ path, onOpenDoc }) {
  const [d, setD] = useState(null); const [err, setErr] = useState('');
  const load = async () => { try { const r = await fetch('/api/doc?path=' + enc(path)); setD(await r.json()); setErr(''); } catch { setErr('ошибка запроса к панели'); } };
  useEffect(() => { load(); const t = setInterval(() => { if (!document.hidden) load(); }, 10000); const vis = () => { if (!document.hidden) load(); }; document.addEventListener('visibilitychange', vis); return () => { clearInterval(t); document.removeEventListener('visibilitychange', vis); }; }, [path]);
  const mdFile = /\.(md|markdown)$/i.test(path);
  const at = d && d.mtime ? new Date(d.mtime * 1000).toLocaleString('ru-RU', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }) : '';
  return html`<div class="doc">
    <div class="doc-meta"><span class="p" title=${path}>${path}</span>${d && d.size != null ? html`<span>${d.size} Б</span>` : null}${at ? html`<span title="изменён">${at}</span>` : null}<button class="ibtn doc-re" title="перечитать файл" onClick=${e => { e.stopPropagation(); load(); }}>↻</button></div>
    ${err ? html`<div class="bad doc-err">${err}</div>` : !d ? html`<div class="dim doc-err">загрузка…</div>` : d.error ? html`<div class="bad doc-err">${d.error}</div>`
      : mdFile ? html`<div class="md" dangerouslySetInnerHTML=${{ __html: md(d.content, d.path) }} onClick=${e => { const a = e.target.closest && e.target.closest('a[data-doc]'); if (a) { e.preventDefault(); onOpenDoc && onOpenDoc(a.getAttribute('data-doc')); } }} />`
        : html`<pre class="doc-pre">${d.content}</pre>`}
  </div>`;
}

export function Panel({ idx, S, by, agents = [], scheme, active, act, onActive, onTab, onCloseTab, onPin, onDrop, onAdd, onInfoMode, onTabInfo, onCloseInfo, infoOpen, infoMode, cards }) {
  const [over, setOver] = useState(false);
  const [tabOver, setTabOver] = useState(null);           // над какой вкладкой тащат: {n, after} — линия до/после
  // мягкий старт: терминалы слотов подключаются по очереди (idx × 400 мс), а не все сразу при обновлении страницы
  const [ready, setReady] = useState(idx === 0); useEffect(() => { if (ready) return; const t = setTimeout(() => setReady(true), idx * 400); return () => clearTimeout(t); }, []);
  const prefs = useTabPrefs(); const [menu, setMenu] = useState(null);   // меню правой кнопки по вкладке: {x, y, n, k}
  useEffect(() => { if (!menu) return; const f = () => setMenu(null), esc = e => { if (e.key === 'Escape') setMenu(null); }; addEventListener('click', f); addEventListener('keydown', esc); addEventListener('blur', f); addEventListener('resize', f); return () => { removeEventListener('click', f); removeEventListener('keydown', esc); removeEventListener('blur', f); removeEventListener('resize', f); }; }, [menu]);
  const name = cur(S), item = by[name], dtab = isDoc(name);
  const closeInfo = useRef(null); closeInfo.current = () => onCloseInfo();
  useEffect(() => {                                           // Esc Esc (two presses within 0.6 s) turns this slot's info mode off; a modal inside it takes one Esc first
    if (!infoOpen || !active) return;
    let last = 0;
    const h = e => { if (e.key !== 'Escape' || e.repeat) return; const t = Date.now(); if (t - last < 600) { last = 0; closeInfo.current(); } else last = t; };
    addEventListener('keydown', h);
    return () => removeEventListener('keydown', h);
  }, [infoOpen, active]);
  const phRef = useRef(null), [phH, setPhH] = useState(34);   // the tab strip's real height: the info window starts below it
  useEffect(() => { const el = phRef.current; if (!el) return; const f = () => setPhH(el.offsetHeight || 34); f(); if (typeof ResizeObserver === 'undefined') return; const ro = new ResizeObserver(f); ro.observe(el); return () => ro.disconnect(); }, [name]);
  const wasOpen = useRef(false);   // the info window closed: the input goes back to this slot's terminal
  useEffect(() => { if (wasOpen.current && !infoOpen) setTimeout(() => dispatchEvent(new Event('termrefocus')), 0); wasOpen.current = infoOpen; }, [infoOpen]);
  const tabsRef = useRef(null);   // активная вкладка всегда видна: при выборе вкладки, смене активного слота/набора вкладок и ширины полоски
  useEffect(() => { scrollActiveTabIntoView(tabsRef.current); }, [name, active, S.tabs.join('+')]);
  useEffect(() => { const el = tabsRef.current; if (!el || typeof ResizeObserver === 'undefined') return; const ro = new ResizeObserver(() => scrollActiveTabIntoView(el)); ro.observe(el); return () => ro.disconnect(); }, [name]);
  // кнопка «+» на панели слота: меню выбора агента (поиск + список из дерева), клик — вкладка в этом слоте
  const [addOpen, setAddOpen] = useState(false), [addQ, setAddQ] = useState(''), [addPos, setAddPos] = useState(null);
  const addBtnRef = useRef(null), addMenuRef = useRef(null), addQRef = useRef(null);
  useEffect(() => {
    if (!addOpen) { setAddPos(null); return; }
    const f = () => setAddOpen(false);
    const out = e => { if ((addMenuRef.current && addMenuRef.current.contains(e.target)) || (addBtnRef.current && addBtnRef.current.contains(e.target))) return; setAddOpen(false); };
    const scr = e => { if (e.target instanceof Node && addMenuRef.current && addMenuRef.current.contains(e.target)) return; setAddOpen(false); };
    const esc = e => { if (e.key === 'Escape') setAddOpen(false); };
    document.addEventListener('pointerdown', out, true); addEventListener('blur', f); addEventListener('resize', f); addEventListener('scroll', scr, true); addEventListener('keydown', esc);
    const t = setTimeout(() => { try { addQRef.current && addQRef.current.focus(); } catch { } }, 0);
    return () => { clearTimeout(t); document.removeEventListener('pointerdown', out, true); removeEventListener('blur', f); removeEventListener('resize', f); removeEventListener('scroll', scr, true); removeEventListener('keydown', esc); };
  }, [addOpen]);
  useLayoutEffect(() => {
    if (!addOpen || !addBtnRef.current || !addMenuRef.current) return;
    const r = addBtnRef.current.getBoundingClientRect(), w = addMenuRef.current.offsetWidth, h = addMenuRef.current.offsetHeight, M = 8;
    let top = r.bottom + 4; if (top + h > innerHeight - M) top = r.top - h - 4;
    setAddPos({ left: clamp(r.right - w, M, Math.max(M, innerWidth - w - M)), top: clamp(top, M, Math.max(M, innerHeight - h - M)) });
  }, [addOpen, addQ]);
  const area = SCHEMES[scheme].a[idx]; const cls = 'panel' + (active ? ' active' : '') + (over ? ' over' : '');
  const dnd = { onDragOver: e => { e.preventDefault(); setOver(true); }, onDragLeave: e => { if (!e.currentTarget.contains(e.relatedTarget)) { setOver(false); setTabOver(null); } }, onDrop: e => { e.preventDefault(); setOver(false); setTabOver(null); const n = e.dataTransfer.getData('text/plain'); if (n) onDrop(n); } };
  const addRaw = addQ.trim(), addNorm = addRaw.toLowerCase();
  const addIsDoc = addRaw.startsWith('/') || addRaw.startsWith('~/');   // путь к документу — вкладка документа, не агент
  const addList = agents.filter(i => !addIsDoc && (!addNorm || i.name.toLowerCase().includes(addNorm) || (i.mark || '').toLowerCase().includes(addNorm)));
  const pickAdd = n => { setAddOpen(false); setAddQ(''); onAdd && onAdd(n); };
  const addBtn = html`<button class=${'k add' + (addOpen ? ' on' : '')} ref=${addBtnRef} title="добавить агента или документ вкладкой в этот слот" onClick=${e => { e.stopPropagation(); onActive(); setAddOpen(o => !o); setAddQ(''); }}>+</button>`;
  const addPop = addOpen && html`<div class="menu addmenu" ref=${addMenuRef} style=${addPos ? `left:${addPos.left}px;top:${addPos.top}px` : 'visibility:hidden;left:0;top:0'} onClick=${e => e.stopPropagation()}>
    <input class="addq" ref=${addQRef} value=${addQ} placeholder="поиск агента или /путь/к/документу" onInput=${e => setAddQ(e.target.value)} onKeyDown=${e => { if (e.key === 'Enter') { if (addIsDoc && addRaw) { e.preventDefault(); pickAdd(docTok(addRaw)); } else if (addList.length) { e.preventDefault(); pickAdd(addList[0].name); } } }} />
    <div class="list">${addIsDoc && html`<div class="it-a" key="doc" title=${'открыть документ вкладкой: ' + addRaw} onClick=${() => pickAdd(docTok(addRaw))}><span class="dtag">📄</span><span class="nm">открыть документ: ${addRaw}</span></div>`}${addList.map(i => html`<div class="it-a" key=${i.name} title=${tip(i)} onClick=${() => pickAdd(i.name)}><span class=${'dot ' + statusClass(i.status)}></span><span class="nm">${i.mark ? i.mark + ' ' : ''}${i.name}</span></div>`)}${!addIsDoc && !addList.length && html`<div class="empty-msg">не найдено</div>`}</div></div>`;
  if (!name) return html`<div class=${cls + ' empty'} style=${'grid-area:' + area} onClick=${onActive} ...${dnd}>${addBtn}${addPop}слот ${idx + 1}: пусто<br /><small>выберите слот и нажмите агента слева, перетащите его сюда — или «+» вверху справа</small></div>`;
  return html`<div class=${cls} style=${'grid-area:' + area} onClick=${onActive} ...${dnd}>
    <div class="ph" ref=${phRef}>
      <div class="tabs" ref=${tabsRef} onWheel=${wheelTabs} onDragOver=${() => { const l = S.tabs[S.tabs.length - 1]; if (!tabOver || tabOver.n !== l || !tabOver.after) setTabOver({ n: l, after: true }); }}>${S.tabs.map((n, k) => { const it = by[n], dt = isDoc(n); return html`<span key=${n} draggable="true" class=${'tab' + (k === S.a ? ' on' : '') + (tabOver && tabOver.n === n ? (tabOver.after ? ' ins-r' : ' ins-l') : '')}
          onDragStart=${e => { e.stopPropagation(); e.dataTransfer.setData('text/plain', n); setTimeout(() => document.body.classList.add('dragging'), 0); }} onDragEnd=${() => { setTabOver(null); document.body.classList.remove('dragging'); }}
          onDragOver=${e => { e.preventDefault(); e.stopPropagation(); setOver(true); const r = e.currentTarget.getBoundingClientRect(); const after = e.clientX > r.left + r.width / 2; if (!tabOver || tabOver.n !== n || tabOver.after !== after) setTabOver({ n, after }); }}
          onDragLeave=${e => { if (!e.currentTarget.contains(e.relatedTarget)) setTabOver(o => (o && o.n === n ? null : o)); }}
          onDrop=${e => { e.preventDefault(); e.stopPropagation(); const after = tabOver && tabOver.n === n && tabOver.after; setTabOver(null); setOver(false); const d = e.dataTransfer.getData('text/plain'); if (d && d !== n) onDrop(d, n, after); }} title=${dt ? docPathOf(n) : n + (it ? ' · ' + statusLabel(it.status) : '')} onClick=${e => { e.stopPropagation(); onActive(); onTab(k); }} onContextMenu=${e => { e.preventDefault(); e.stopPropagation(); setMenu({ x: e.clientX, y: e.clientY, n, k }); }}>
          <span class=${'dot ' + (it ? statusClass(it.status) : dt ? 'docd' : '')}></span><span class="tcol">${dt ? html`<b>📄 ${docLabel(n)}</b>` : html`<b>${it && it.mark ? it.mark + ' ' : ''}${InboxMode({ i: it, show: prefs })}${n}</b><span class="mt tm"><${Meta} i=${it} show=${prefs} /></span>`}</span>${!it && !dt && html`<small>нет вкладки</small>`}${(S.p || []).includes(n) && html`<span class="pn on" title="закреплена: клик по другому агенту не заменит её — открепить" onClick=${e => { e.stopPropagation(); onPin(n); }}>📌</span>`}${!(S.p || []).includes(n) && html`<span class="x" title="закрыть вкладку" onClick=${e => { e.stopPropagation(); onCloseTab(k); }}>✕</span>`}</span>`; })}</div>
${addBtn}
<button class=${'k info' + (infoMode ? ' on' : '')} title=${infoMode ? 'режим информации слота включён: каждая вкладка слота показывает информацию — выключить (Esc Esc)' : 'включить режим информации слота: каждая вкладка показывает информацию вместо терминала'} onClick=${e => { e.stopPropagation(); onActive(); onInfoMode(!infoMode); }}>ⓘ</button>
</div>
    ${addPop}
    ${menu && html`<div class="menu tabmenu" style=${'position:fixed;left:' + Math.min(menu.x, innerWidth - 230) + 'px;top:' + Math.min(menu.y, innerHeight - 220) + 'px'} onClick=${e => e.stopPropagation()}>
      <div class="menu-it" onClick=${() => { onPin(menu.n); setMenu(null); }}>${(S.p || []).includes(menu.n) ? '📌 Открепить' : '📌 Закрепить'}</div>
      ${!isDoc(menu.n) && html`<div class="menu-it" onClick=${() => { const k = menu.k; setMenu(null); onTabInfo(k); }}>ⓘ ${infoMode || (cards && cards.has(menu.n)) ? 'Скрыть информацию' : 'Информация'}</div>`}
      ${!(S.p || []).includes(menu.n) && html`<div class="menu-it" onClick=${() => { onCloseTab(menu.k); setMenu(null); }}>✕ Закрыть вкладку</div>`}
      ${!isDoc(menu.n) && html`<hr /><div class="lbl">Показывать на вкладке</div>
      ${TAB_FIELDS.map(([k, l]) => html`<div class="menu-it" onClick=${() => setTabPref(k, prefs[k] === false)}>${prefs[k] === false ? '☐' : '☑'} ${l}</div>`)}`}</div>`}
    ${infoOpen && !dtab && html`<div class="slotcard" style=${'top:' + phH + 'px'} onClick=${e => e.stopPropagation()}><${Agent} key=${name} name=${name} onClose=${() => onCloseInfo()} /></div>`}
    ${dtab ? html`<${DocTab} key=${name} path=${docPathOf(name)} onOpenDoc=${p => onAdd(docTok(p))} />` : item && item.live === false && !item.remote ? html`<pre class="pb">не запущен — ▶ в меню «⋯» агента слева; информация и настройки — в окне ⓘ вкладки</pre>` : item && item.remote && !item.term ? html`<pre class="pb">удалённый агент (узел ${item.node}): только чтение — терминал не настроен (attach в конфиге узла); данные — в информации вкладки (правая кнопка по вкладке → ⓘ Информация)</pre>` : item && item.mux === 'bg' ? html`<div class="pb">фоновая сессия (claude --bg) — вкладки tmux нет; <button class="btn inline" id="bg-to-tab" title="остановить фоновую и открыть её в tmux-вкладке (aia up <name>)" onClick=${e => { e.stopPropagation(); act('up', name, 'Во вкладку'); }}>Во вкладку</button> или <code>aia tab attach ${name}</code>; информация и настройки — в окне ⓘ вкладки</div>` : item ? (ready ? html`<${Term} key=${name} item=${item} onEnter=${onActive} active=${active && !infoOpen} />` : html`<pre class="pb">подключение…</pre>`) : html`<pre class="pb">вкладки нет — сессия не поднята?</pre>`}
    <div class="dropz" ...${dnd}></div>
  </div>`;
}
