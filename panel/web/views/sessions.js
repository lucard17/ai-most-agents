// Раздел «Сессии»: слева категории и агенты со статусами, справа слоты по схеме (и карточка агента, если открыта). Состояние (схема, слоты, свёрнутые, карточка) — в адресе.
import { html, usePoll, watchTopics, navigate, parseHash, dec, enc, post, fmtIdle, statusClass, statusLabel, useLocal, startDrag, clamp, Chev, isPaletteKey } from '/ui/kit.js';
import { useState, useEffect, useRef, useLayoutEffect } from 'preact/hooks';
import { Agent } from '/views/agent.js';
import { runAction, PROVIDERS } from '/ui/actions.js';
import { LimitRow } from '/ui/limits.js';
import { md } from '/ui/md.js';

// Вкладка документа: токен в полосе слота — «doc~<base64url(путь)>» (алфавит без + ! * — безопасно для o= в адресе);
// подпись — имя файла. Токен живёт в `o=` как имя агента: ✕, перетаскивание, закрепление, раскладки, F5.
const DOC_P = 'doc~';
const b64u = s => { let b = ''; for (const c of new TextEncoder().encode(s)) b += String.fromCharCode(c); return btoa(b).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, ''); };
const docTok = p => DOC_P + b64u(String(p || ''));
const isDoc = t => typeof t === 'string' && t.startsWith(DOC_P);
const docPathOf = t => { try { const b = t.slice(DOC_P.length).replace(/-/g, '+').replace(/_/g, '/'); return new TextDecoder().decode(Uint8Array.from(atob(b), c => c.charCodeAt(0))); } catch { return ''; } };
const docLabel = t => { const p = docPathOf(t); return p.split('/').pop() || p; };

const UNGROUPED = 'Без категории';
export const SCHEMES = {
  '1': { n: 1, t: '"a"', a: ['a'], l: '1' }, '2h': { n: 2, t: '"a b"', a: ['a', 'b'], l: '▥ 2' }, '2v': { n: 2, t: '"a" "b"', a: ['a', 'b'], l: '▤ 2' },
  '3h': { n: 3, t: '"a b c"', a: ['a', 'b', 'c'], l: '▥ 3' }, '3v': { n: 3, t: '"a" "b" "c"', a: ['a', 'b', 'c'], l: '▤ 3' }, '4': { n: 4, t: '"a b" "c d"', a: ['a', 'b', 'c', 'd'], l: '▦ 4' },
  '6': { n: 6, t: '"a b c" "d e f"', a: ['a', 'b', 'c', 'd', 'e', 'f'], l: '▦ 6' }, '1+2': { n: 3, t: '"a b" "a c"', a: ['a', 'b', 'c'], l: '◧ 1+2' },
  '1+3': { n: 4, t: '"a b" "a c" "a d"', a: ['a', 'b', 'c', 'd'], l: '◧ 1+3' }, '2+1': { n: 3, t: '"a b" "c c"', a: ['a', 'b', 'c'], l: '⬒ 2+1' } };

// состояние из адреса
function readState(params) {
  let scheme = SCHEMES[params.s] ? params.s : '2h';
  const n = SCHEMES[scheme].n;
  const T = (params.o ? params.o.split(',').map(x => parseSlot(dec(x))) : []).slice(0, n); while (T.length < n) T.push({ tabs: [], a: 0 });
  const slots = T.map(cur);
  const collapsed = new Set(params.c ? params.c.split(',').filter(Boolean).map(dec) : []);
  const info = new Set((params.i || '').split('').filter(d => /[0-9]/.test(d)).map(Number));   // the slots whose info mode is on (`i=02`): every tab of such a slot shows its info
  const cards = new Set((params.f || '').split(',').filter(Boolean).map(dec));               // agents whose own tab shows its info window (`f=имя,имя`) — not the slot's mode
  return { scheme, T, slots, collapsed, info, cards, limOpen: params.l === '1', zen: params.z === '1', sideCollapsed: params.sb === '1', topCollapsed: params.st === '1', card: params.a ? dec(params.a) : '' };   // `a=<agent>` is only a link: it puts the agent into a slot and opens its own info; `l=1` — the limits block is open; `z=1` — zen mode (only the slots); `sb=1` — the side panel is collapsed to a strip; `st=1` — the sidetop module is collapsed to a compact row
}
// слот = вкладки «a+b+c», активная помечена «*» (имена агентов — только [A-Za-z0-9._-])
const parseSlot = x => {
  if (x && typeof x === 'object') return { p: [], ...x };
  const t = String(x || '').split('+').filter(Boolean), nm = n => n.replace(/[!*]/g, '');
  return { tabs: t.map(nm), a: Math.max(0, t.findIndex(n => n.endsWith('*') || n.includes('*'))), p: t.filter(n => n.includes('!')).map(nm) };
};
const showSlot = S => S.tabs.map((n, i) => n + ((S.p || []).includes(n) ? '!' : '') + (i === S.a && S.tabs.length > 1 ? '*' : '')).join('+');
const cur = S => S.tabs[S.a] || '';
const writeState = (scheme, T, collapsed, info = new Set(), cards = new Set()) => { const p = parseHash().params; const on = [...info].filter(k => k < T.length).sort();
  const cd = [...cards].filter(n => T.some(S => S.tabs.includes(n)));
  navigate('/sessions', {
  s: scheme, o: T.some(S => S.tabs.length) ? T.map(S => enc(showSlot(S))).join(',') : '', c: [...collapsed].map(enc).join(','), i: on.join(''),
  f: cd.map(enc).join(','), a: '', l: p.l || '', z: p.z || '', sb: p.sb || '', st: p.st || '',
  ct: on.length || cd.length ? p.ct || '' : '' }); };   // the info tab (ct) lives while any info window is open; `l=1` (limits open), `z=1` (zen mode), `sb=1` (side panel collapsed) and `st=1` (sidetop collapsed) survive every state write

// границы между слотами: по шаблону областей находим, где граница есть (соседние клетки — разные области), и тянем доли fr
const gridOf = t => t.split('" "').map(r => r.replace(/"/g, '').trim().split(/\s+/));
function boundaries(g) {
  const R = g.length, C = g[0].length, cols = [], rows = [];
  for (let k = 0; k < C - 1; k++) { let st = null; for (let r = 0; r <= R; r++) { const has = r < R && g[r][k] !== g[r][k + 1]; if (has && st === null) st = r; if (!has && st !== null) { cols.push({ k, from: st, to: r }); st = null; } } }
  for (let k = 0; k < R - 1; k++) { let st = null; for (let c = 0; c <= C; c++) { const has = c < C && g[k][c] !== g[k + 1][c]; if (has && st === null) st = c; if (!has && st !== null) { rows.push({ k, from: st, to: c }); st = null; } } }
  return { cols, rows };
}
const PAD = 6, GAP = 6, HW = 8;                                 // как в #main: отступ и промежуток; HW — толщина захвата

const layOf = v => Array.isArray(v) ? { scheme: v.length <= 1 ? '1' : v.length == 2 ? '2h' : v.length <= 4 ? '4' : '6', slots: v } : v;
const pad = (a, n) => a.map(x => typeof x === 'object' ? showSlot(x) : x).concat(Array(12).fill('')).slice(0, n).join('\u0001');

// Глобальный режим ящика ai-most (`/api/session-mode`): одно значение на все роли, личные режимы ролей не трогаются;
// off — глобальный режим не установлен (файл .global-mode удаляется).
const GM_VALUES = ['off', 'cli', 'auto', 'chat'];
const GM_TEXT = { off: 'глобальный режим не установлен', cli: 'все в cli, живые фоновые остаются в чате', auto: 'у каждой роли свой режим', chat: 'все сессии в чате' };
const GM_TIP = { off: 'не устанавливать глобальный режим: файл .global-mode удаляется, каждая роль ведёт себя по своему файлу режима', cli: 'все роли в cli: сессии ждут /inbox; живые фоновые сессии остаются в чате', auto: 'записать auto: каждая роль ведёт себя по своему файлу режима', chat: 'все роли в чате: ящик будит сессию и отдаёт события посреди хода, вопросы в чат' };

// Кусочки шапки #sidetop, которые можно запинить: в свёрнутом виде (st=1) видны запиненные. Список — в localStorage ui.stPins (настройка браузера, как ui.sideW), не в адресе.
const ST_PIECES = [['side', 'свернуть панель'], ['zen', 'zen-режим'], ['schemes', 'схемы слотов'], ['lim', 'Провайдеры'], ['gm', 'Режим ящика']];

// Что показывать на вкладке слота (хранится в браузере; по умолчанию всё). Меняется в меню правой кнопки по вкладке.
const TAB_FIELDS = [['provider', 'провайдер'], ['model', 'модель'], ['ctx', 'контекст %'], ['idle', 'время в статусе'], ['unread', 'непрочитанное']];
const readPrefs = () => { try { return JSON.parse(localStorage.getItem('tabShow') || '{}'); } catch { return {}; } };
let tabPrefs = readPrefs();
const setTabPref = (k, v) => { tabPrefs = { ...tabPrefs, [k]: v }; try { localStorage.setItem('tabShow', JSON.stringify(tabPrefs)); } catch { } dispatchEvent(new Event('tabprefs')); };
function useTabPrefs() { const [, tick] = useState(0); useEffect(() => { const f = () => tick(n => n + 1); addEventListener('tabprefs', f); return () => removeEventListener('tabprefs', f); }, []); return tabPrefs; }

// провайдер live-сессии: её AIA_LAUNCHER (`claude-go` → go, `claude-minimax` → minimax); пусто — обычный claude
const provOf = i => !i || i.launcher === undefined ? '' : ['mcode', 'codex'].includes(i.launcher) ? i.launcher : i.launcher ? i.launcher.replace('claude-', '') : 'claude';
const isExt = i => !!i && ['mcode', 'codex'].includes(i.launcher);
// ctx — отдельно: у вкладки он второй строкой под названием, в списке слева — в общем ряду
const Ctx = ({ i, show = {} }) => show.ctx !== false && i && i.ctx != null ? html`<span class=${'cx badge' + (i.ctx >= 85 ? ' c' : i.ctx >= 70 ? ' w' : '')} title="занято окна контекста, %">${i.ctx}%</span>` : null;
// режим ящика ai-most: эффективный cli|chat (inbox_mode), личный значение роли (auto/chat/cli) и источник
const inboxModeTip = i => 'режим ящика ai-most: ' + i.inbox_mode + (i.inbox_mode_value === 'auto' ? ' (auto → ' + i.inbox_mode + ')' : ' (личный ' + i.inbox_mode_value + ')') + ' · ' + (i.inbox_mode_src || '');
const InboxMode = ({ i, show = {} }) => i && i.inbox_mode ? html`<span class=${'ibm ic ' + i.inbox_mode + (i.inbox_mode_value === 'auto' ? ' auto' : '') + (show.unread !== false && i.unread ? ' hasub' : '')} title=${inboxModeTip(i)}>${i.inbox_mode === 'chat' ? '💬' : '⌨️'}${show.unread !== false && i.unread ? html`<span class="ubc" title=${'непрочитано в ящике: ' + i.unread}>${i.unread > 99 ? '99+' : i.unread}</span>` : null}</span>` : null;
function Meta({ i, show = {} }) {                                 // порядок бейджей: провайдер -> модель -> контекст -> прочее
  if (!i) return null;
  return html`${show.provider !== false && provOf(i) && html`<span class="lc" title="провайдер">${provOf(i)}</span>`}
    ${show.model !== false && i.model && html`<span class="ml" title="модель">${i.model}</span>`}
    ${Ctx({ i, show })}
    ${show.idle !== false && i.idle != null && html`<span title="с последнего изменения статуса">${fmtIdle(i.idle)}</span>`}`;
}

// Провайдеры (aia limits): строка подписки — общий кирпич /ui/limits.js (тот же вид в «Расходах»).
// Агент, переезжающий из слота в слот: пока старый терминал закрывает соединение, новый не открывается (иначе два клиента
// одного окна подключаются одновременно и спорят за размер — терминалы чернеют, страница виснет). Пауза — заглушка вместо iframe.
const held = new Set();
const HOLD_MS = 700;
const hold = name => { held.add(name); setTimeout(() => { held.delete(name); dispatchEvent(new Event('termhold')); }, HOLD_MS); };

// Живой терминал окна tmux (ttyd за /term/): ввод как в настоящем терминале; фокус — при наведении мыши.
function Term({ item, onEnter, active }) {
  const [, tick] = useState(0); useEffect(() => { const h = () => tick(n => n + 1); addEventListener('termhold', h); return () => removeEventListener('termhold', h); }, []);
  const f = useRef(null); const enter = useRef(onEnter); enter.current = onEnter;
  // Клик/фокус внутри терминала (тот же origin — слушаем документ iframe) делает слот активным
  // Слот становится активным от нажатия мыши в терминале, а не от фокуса: ttyd сам хватает фокус при (пере)подключении — такой фокус
  // из неактивного слота сбрасываем, иначе ввод уходит в слот, который человек не выбирал (в том числе в тот, где tmux не открылся).
  const activeRef = useRef(active); activeRef.current = active;
  const hover = useRef(false);
  const watch = () => { try {
    const d = f.current.contentDocument; let down = 0;
    d.addEventListener('mousedown', () => { down = Date.now(); enter.current && enter.current(); }, true);
    d.addEventListener('focusin', () => { if (!activeRef.current && Date.now() - down > 800) { try { d.activeElement && d.activeElement.blur(); } catch { } try { f.current.blur(); } catch { } for (const ms of [0, 120, 500]) setTimeout(() => parent.dispatchEvent(new Event('termrefocus')), ms); } }, true);
    // Ctrl+Alt+P (в Electron ещё Ctrl+Shift+P) из фокуса терминала открывает панель быстрого доступа (сам терминал клавишу не получает)
    d.addEventListener('keydown', e => { if (isPaletteKey(e)) { e.preventDefault(); e.stopPropagation(); parent.dispatchEvent(new Event('quick-open')); } }, true);
  } catch { } };
  // ttyd рисует серую плашку «80x24» при каждом изменении размера — прячем (у неё нет класса, узнаём по стилю)
  const hideOverlay = () => { try { const d = f.current.contentDocument, st = d.createElement('style'); st.textContent = 'div[style*="font-size: xx-large"]{display:none !important}' + '*{scrollbar-width:thin;scrollbar-color:#424242 transparent}::-webkit-scrollbar{width:10px;height:10px}::-webkit-scrollbar-track{background:transparent}::-webkit-scrollbar-thumb{background:#424242;border-radius:0;border:2px solid transparent;background-clip:padding-box}::-webkit-scrollbar-thumb:hover{background:#4f4f4f;background-clip:padding-box}'; d.head.appendChild(st); } catch { } };
  // Браузерный xterm.js отдаёт Ctrl+Enter и Shift+Enter как обычный Enter — Claude не отличает отправку от новой строки.
  // Подменяем их на «расширенные» клавиши (CSI u), tmux (extended-keys on) доносит их до Claude. Ждём, пока ttyd создаст window.term.
  const keys = () => {
    let n = 0; const t0 = setInterval(() => {
      try {
        const w = f.current.contentWindow, t = w.term;
        if (t && t.attachCustomKeyEventHandler) {
          clearInterval(t0);
          t.attachCustomKeyEventHandler(e => {
            if (e.type !== 'keydown' || e.key !== 'Enter' || e.isComposing || e.altKey || e.metaKey || !(e.ctrlKey !== e.shiftKey)) return true;
            e.preventDefault(); t.input(e.ctrlKey ? '\x1b[13;5u' : '\x1b[13;2u', true); return false;   // 5 = Ctrl, 2 = Shift
          });
        }
      } catch { }
      if (++n > 50) clearInterval(t0);
    }, 100);
  };
  const focus = () => { try { const d = f.current.contentDocument; const t = d && d.querySelector('textarea'); (t || f.current.contentWindow).focus(); } catch { f.current && f.current.focus(); } };
  // Клик внутри терминала (iframe) до страницы не доходит — но окно страницы теряет фокус, а activeElement становится этим iframe: так узнаём, что кликнули сюда.
  useEffect(() => { const h = () => setTimeout(() => { if (document.activeElement === f.current && onEnter) { if (hover.current) onEnter(); else if (!activeRef.current) { try { f.current.blur(); } catch { } } } }, 0); addEventListener('blur', h); return () => removeEventListener('blur', h); }, [onEnter]);
  useEffect(() => { if (active) focus(); }, [active]);
  useEffect(() => { const h = () => { if (activeRef.current) focus(); }; addEventListener('termrefocus', h); return () => removeEventListener('termrefocus', h); }, []);                // слот стал активным — ввод идёт в него (ttyd сам тоже любит забирать фокус при переподключении)
  if (held.has(item.name)) return html`<div class="term dim" style="display:flex;align-items:center;justify-content:center">переносится…</div>`;
  return html`<iframe class="term" ref=${f} onMouseEnter=${() => { hover.current = true; }} onMouseLeave=${() => { hover.current = false; }} onLoad=${() => { hideOverlay(); keys(); watch(); if (active) focus(); else { try { f.current.contentDocument.activeElement.blur(); } catch { } } }} title=${item.name}
    src=${item.remote ? '/term/?arg=' + enc('node:' + item.node) + '&arg=' + enc(item.remote_name) : '/term/?arg=' + enc(item.tsession) + '&arg=' + enc(item.window)}></iframe>`;
}

// Меню «⋯» у агента: действия зависят от состояния (не запущен / жив, )
// подсказка по агенту: всё, что раньше занимало вторую строку
const tip = i => [statusLabel(i.status), i.detail, i.model, i.launcher && i.launcher.replace('claude-', ''), i.inbox_mode ? 'ящик: ' + i.inbox_mode : '', i.idle != null ? 'в этом статусе ' + fmtIdle(i.idle) : ''].filter(Boolean).join(' · ');

function RowMenu({ item, cats = [], cur = '', onMove, onAct, onCard }) {
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState(null);                       // {left, top} в пикселях окна; null — ещё не измерено
  const btn = useRef(null), menu = useRef(null);
  useEffect(() => {
    if (!open) { setPos(null); return; }
    const f = () => setOpen(false);
    // снаружи меню: нажатие в захвате (до чужих stopPropagation), уход фокуса (клик в iframe терминала), Esc; внутри меню и на ⋯ — не закрывать
    const out = e => { if ((menu.current && menu.current.contains(e.target)) || (btn.current && btn.current.contains(e.target))) return; setOpen(false); };
    const esc = e => { if (e.key === 'Escape') setOpen(false); };
    document.addEventListener('pointerdown', out, true); addEventListener('blur', f); addEventListener('keydown', esc); addEventListener('resize', f); addEventListener('scroll', f, true);
    return () => { document.removeEventListener('pointerdown', out, true); removeEventListener('blur', f); removeEventListener('keydown', esc); removeEventListener('resize', f); removeEventListener('scroll', f, true); };
  }, [open]);
  useLayoutEffect(() => {                                     // меню целиком во viewport: вниз, если не влезает — вверх, иначе прижать и дать прокрутку
    if (!open || !btn.current || !menu.current) return;
    const r = btn.current.getBoundingClientRect(), w = menu.current.offsetWidth, h = menu.current.offsetHeight, M = 8;
    let top = r.bottom + 4; if (top + h > innerHeight - M) top = r.top - h - 4;
    setPos({ left: clamp(r.right - w, M, Math.max(M, innerWidth - w - M)), top: clamp(top, M, Math.max(M, innerHeight - h - M)) });   // в любом случае целиком во viewport
  }, [open]);
  const live = item.live !== false, remote = !!item.remote;
  // «Спросить про сессию»: копируем строку с именем и ссылкой — её вставляют в вопрос другой сессии, та по имени читает /api/agent
  const copyRef = e => {
    e.stopPropagation(); setOpen(false);
    const t = `Сессия «${item.name}» (${item.mux || 'не запущена'}${cur ? ', категория ' + cur : ''}): ${location.origin}/#/sessions?s=2h&a=${enc(item.name)}`;
    (navigator.clipboard ? navigator.clipboard.writeText(t) : Promise.reject()).catch(() => { const a = document.createElement('textarea'); a.value = t; document.body.appendChild(a); a.select(); document.execCommand('copy'); a.remove(); });
  };
  const mv = cat => e => { e.stopPropagation(); setOpen(false); onMove(item.name, cat); };
  const catItems = html`<hr /><div class="lbl">В категорию</div>${cats.filter(c => c !== cur).map(c => html`<div class="sub" onClick=${mv(c)}>→ ${c}</div>`)}${cur && html`<div class="sub" onClick=${mv('')}>→ Без категории</div>`}`;
  const go = (a, label, provider = '', ask = true) => e => { e.stopPropagation(); setOpen(false); onAct(a, item.name, label, provider, ask); };
  return html`<span class="rm" ref=${btn} onClick=${e => { e.stopPropagation(); setOpen(!open); }}>⋯${open && html`<div class="menu" ref=${menu} style=${pos ? `left:${pos.left}px;top:${pos.top}px` : 'visibility:hidden;left:0;top:0'} onClick=${e => e.stopPropagation()}>
    ${remote ? html`<div class="lbl">узел ${item.node}${item.term || (item.ops || []).length ? '' : ': только чтение'}</div>${(item.ops || []).includes('restart') ? html`<div class="menu-it" onClick=${go('restart', 'Перезапустить')}>↻ Перезапустить</div>` : null}${(item.ops || []).includes('close') ? html`<div class="menu-it" onClick=${go('close', 'Закрыть сессию')}>✕ Закрыть сессию</div>` : null}${catItems}<hr /><div class="menu-it" onClick=${copyRef}>⧉ Скопировать для вопроса</div><div class="menu-it" onClick=${e => { e.stopPropagation(); setOpen(false); onCard(); }}>ⓘ Карточка</div>`
      : isExt(item) ? (live
        ? html`<div class="menu-it" onClick=${go('restart', 'Перезапустить')}>↻ Перезапустить</div>
        <div class="menu-it" onClick=${go('close', 'Закрыть сессию')}>✕ Закрыть сессию</div>
        ${catItems}<hr /><div class="menu-it" onClick=${copyRef}>⧉ Скопировать для вопроса</div><div class="menu-it" onClick=${e => { e.stopPropagation(); setOpen(false); onCard(); }}>ⓘ Карточка</div>`
        : html`<div class="menu-it" onClick=${go('up', 'Поднять', '', false)}>▶ Поднять</div>
        ${catItems}<hr /><div class="menu-it" onClick=${copyRef}>⧉ Скопировать для вопроса</div><div class="menu-it" onClick=${e => { e.stopPropagation(); setOpen(false); onCard(); }}>ⓘ Карточка</div>`)
      : !live ? html`<div class="menu-it" onClick=${go('up', 'Поднять', '', false)}>▶ Поднять</div>
        ${PROVIDERS.map(p => html`<div class="sub" onClick=${go('up', 'Поднять на ' + p, p)}>▶ на ${p}</div>`)}
        ${catItems}<hr /><div class="menu-it" onClick=${copyRef}>⧉ Скопировать для вопроса</div><div class="menu-it" onClick=${go('forget', 'Убрать из списка')}>Убрать из списка</div>`
      : html`<div class="menu-it" onClick=${go('restart', 'Перезапустить')}>↻ Перезапустить</div>
        ${PROVIDERS.map(p => html`<div class="sub" onClick=${go('restart', 'Перезапустить на ' + p, p)}>↻ на ${p}</div>`)}
        
        <div class="menu-it" onClick=${go('compact', 'Попросить сжаться')}>Сжать контекст</div>
        <div class="menu-it" onClick=${go('close', 'Закрыть сессию')}>✕ Закрыть сессию</div>
        ${catItems}<hr /><div class="menu-it" onClick=${copyRef}>⧉ Скопировать для вопроса</div><div class="menu-it" onClick=${e => { e.stopPropagation(); setOpen(false); onCard(); }}>ⓘ Карточка</div>`}
  </div>`}</span>`;
}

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

function Panel({ idx, S, by, agents = [], scheme, active, onActive, onTab, onCloseTab, onPin, onDrop, onAdd, onInfoMode, onTabInfo, onCloseInfo, infoOpen, infoMode, cards }) {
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

// Последнее непустое состояние слотов — в localStorage: вкладка зависла или закрыта, адрес потерян — страница без параметров поднимает его сама.
const LAST = 'lastSessions';
const DROP_DELAY_MS = 200;
const loadLast = () => { try { const v = JSON.parse(localStorage.getItem(LAST) || 'null'); return v && typeof v.o === 'string' && v.o ? v : null; } catch { return null; } };

export function Sessions({ route, onTitle }) {
  const { scheme, T, slots, collapsed, info, cards, limOpen, zen, sideCollapsed, topCollapsed, card } = readState(route.params);
  const toggleZen = () => { const p = { ...route.params }; if (zen) delete p.z; else p.z = '1'; navigate('/sessions', p); };
  const toggleSide = () => { const p = { ...route.params }; if (sideCollapsed) delete p.sb; else p.sb = '1'; navigate('/sessions', p); };   // состояние в адресе: ссылка/перезагрузка/F5/«назад» предсказуемы; ширина панели — в ui.sideW и не теряется
  const toggleTop = () => { const p = { ...route.params }; if (topCollapsed) delete p.st; else p.st = '1'; navigate('/sessions', p); };   // свёрнутость шапки — в адресе, как z/sb/l; пины — в ui.stPins (настройка браузера)
  useEffect(() => {                                           // Esc выходит из zen; открытые меню/модалки/карточка/поле ввода забирают Esc первыми
    if (!zen) return;
    const h = e => {
      if (e.key !== 'Escape' || e.repeat || e.defaultPrevented) return;
      const t = e.target; if (t && t.closest && t.closest('input, textarea, select')) return;
      if (document.querySelector('.menu, .cmodal-bg, .modal-bg, .slotcard')) return;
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
  const [layouts, setLayouts] = useState({}); const [active, setActive] = useState(0); const [q, setQ] = useState('');
  const [gd, setGd] = useState(null);                       // категории: {order, assign} — свободные метки, не сессии мультиплексора
  const [dropOn, setDropOn] = useState('');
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
  const [rowOver, setRowOver] = useState(null);              // над какой строкой агента тащат: {name, after} — линия до/после
  const [toast, setToast] = useState(null);                  // результат последнего действия
  const act = async (action, name, label, provider = '', ask = true) => {
    const r = await runAction(action, name, { label, provider, ask, onStart: () => setToast({ text: `${label} «${name}»…`, wait: true }) });
    if (r === null) { setToast(null); return null; }
    if (action === 'forget' && !r.rc) fetch('/api/groups').then(x => x.json()).then(setGd).catch(() => { });   // свои копии категорий без забытого
    setToast({ text: `${label} «${name}»: ${r.rc ? 'не удалось' : 'готово'}\n${(r.out || '').trim().slice(-500)}`, bad: !!r.rc });
    setTimeout(() => setToast(t => (t && !t.wait ? null : t)), 25000);
    return r;
  };
  useEffect(() => { fetch('/api/layouts').then(r => r.json()).then(setLayouts); fetch('/api/groups').then(r => r.json()).then(setGd); }, []);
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
    const names = tree.groups.flatMap(x => x.items.map(i => i.name)).filter(n => n !== agent && /^[A-Za-z0-9._-]{1,60}$/.test(n));   // вкладки вроде «Tab #1» — не агенты, сервер их не примет; порядок, который сейчас на экране
    let at = before && before !== agent ? names.indexOf(before) : -1;
    if (at < 0) { at = names.length; for (let k = 0; k < names.length; k++) if (cat(names[k]) === g) at = k + 1; }   // в конец своей категории
    if (at >= names.length && !names.some(n => cat(n) === g)) at = names.length;
    names.splice(at, 0, agent);
    saveGroups({ order: gd.order, assign, rank: names });
  };
  const moveGroup = (g, dir) => { const o = gd.order.slice(), i = o.indexOf(g), j = i + dir; if (j < 0 || j >= o.length) return; [o[i], o[j]] = [o[j], o[i]]; saveGroups({ ...gd, order: o }); };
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
  const S = SCHEMES[scheme]; const ql = q.toLowerCase();
  const presetName = Object.keys(layouts).find(same) || '';
  const titleText = presetName || (slots.filter(x => x).length ? slots.filter(x => x).slice(0, 3).join(', ') : '');
  useEffect(() => { if (onTitle) onTitle(titleText); return () => onTitle && onTitle(''); }, [titleText]);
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
  const [sideW, setSideW] = useLocal('ui.sideW', 300); const [drawerW, setDrawerW] = useLocal('ui.drawerW', 560);
  const mainRef = useRef(null);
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
  const schemeChips = html`<div id="schemes">${Object.keys(SCHEMES).map(k => html`<span class=${'sc' + (k === scheme ? ' on' : '')} title=${'схема ' + k} onClick=${() => setScheme(k)}>${SCHEMES[k].l}</span>`)}</div>`;
  const pinMenu = pinsOpen && html`<div class="menu pinmenu" ref=${pinsMenuRef} style=${pinsPos ? `left:${pinsPos.left}px;top:${pinsPos.top}px` : 'visibility:hidden;left:0;top:0'} onClick=${e => e.stopPropagation()}>
    <div class="lbl">видно в свёрнутом виде</div>
    ${ST_PIECES.map(([id, l]) => html`<div class="menu-it" key=${id} onClick=${() => togglePin(id)}>${stPins.includes(id) ? '☑' : '☐'} ${l}</div>`)}</div>`;
  return html`<div id="side" class=${zen ? 'zen-hide' : sideCollapsed ? 'side-collapsed' : ''} style=${'width:' + sideW + 'px'}>
      ${sideCollapsed && html`<button id="side-on" class="sidetoggle" title="развернуть панель агентов (категории, схемы, раскладки, провайдеры)" onClick=${toggleSide}>»</button>`}
      <div id="sidetop" class=${topCollapsed ? 'top-collapsed' : ''}>
      <div id="stbar">
      ${topCollapsed ? html`<button id="top-on" class="sidetoggle" title="развернуть шапку панели — раскладки, провайдеры, режим ящика, поиск" onClick=${toggleTop}><${Chev} open=${true} /></button>` : html`<button id="side-off" class="sidetoggle" title="свернуть панель агентов — слоты займут всё место" onClick=${toggleSide}>«</button>`}
      <button id="pins-btn" class="sidetoggle" ref=${pinsBtnRef} title="что видно в свёрнутом виде шапки — закрепите нужные кусочки (сохраняется в браузере)" onClick=${e => { e.stopPropagation(); setPinsOpen(o => !o); }}>⋯</button>
      ${topCollapsed ? html`${stPins.includes('side') && html`<button class="sidetoggle" title="свернуть панель агентов — слоты займут всё место" onClick=${toggleSide}>«</button>`}${stPins.includes('zen') && html`<button class="sidetoggle" title="zen-режим: только слоты, максимум места рабочим окнам (выход — Esc)" onClick=${toggleZen}>⛶</button>`}${stPins.includes('schemes') && schemeChips}${stPins.includes('lim') && html`<button class="sidetoggle" title="провайдеры: лимиты подписок — раскрыть шапку с лимитами" onClick=${openLim}><${Chev} /> Провайдеры</button>`}${stPins.includes('gm') && html`<button class="sidetoggle" title="режим ящика — раскрыть шапку" onClick=${expandTop}>✉ Режим ящика</button>`}` : html`<button id="zen-on" class="sidetoggle" title="zen-режим: только слоты, максимум места рабочим окнам (выход — Esc)" onClick=${toggleZen}>⛶ zen</button>`}
      </div>
      ${topCollapsed ? null : html`<div id="lay">
        <div class="lay-h" onClick=${() => setLayOpen(!layOpen)} title="схемы слотов и сохранённые раскладки"><${Chev} open=${layOpen} /> Раскладки <small class="dim">${Object.keys(layouts).length}${Object.keys(layouts).find(same) ? ' · ' + Object.keys(layouts).find(same) : ''}</small></div>
        ${layOpen && html`<div class="lay-l">${schemeChips}${Object.keys(layouts).map(n => { const v = layOf(layouts[n]); return html`<div class=${'lay-i' + (same(n) ? ' on' : '')} title=${v.scheme + ': ' + v.slots.filter(x => x).join(' | ')}
            onClick=${() => { const sc = SCHEMES[v.scheme] ? v.scheme : '4'; go(sc, v.slots.slice(0, SCHEMES[sc].n)); }}><span class="nm">${n}</span>
            <span class="lay-a" title="заменить текущими слотами" onClick=${e => { e.stopPropagation(); if (!allTabs.length) return alert('Сначала поставьте сессии в слоты'); if (confirm(`Заменить раскладку «${n}» текущими слотами?`)) saveLay({ ...layouts, [n]: { scheme, slots: T.map(showSlot) } }); }}>⟳</span>
            <span class="lay-a" title="переименовать" onClick=${e => { e.stopPropagation(); const m = (prompt('Новое название раскладки', n) || '').trim(); if (!m || m === n) return; if (layouts[m] && !confirm(`Раскладка «${m}» есть — заменить?`)) return; const d = {}; for (const k of Object.keys(layouts)) { if (k === n) d[m] = layouts[n]; else if (k !== m) d[k] = layouts[k]; } saveLay(d); }}>✎</span>
            <span class="lay-a" title="удалить" onClick=${e => { e.stopPropagation(); if (confirm(`Удалить раскладку «${n}»?`)) { const d = { ...layouts }; delete d[n]; saveLay(d); } }}>✕</span></div>`; })}
          ${!Object.keys(layouts).length && html`<div class="dim lay-e">пока нет сохранённых</div>`}
          <div class="lay-i add" onClick=${() => { if (!allTabs.length) return alert('Сначала поставьте сессии в слоты'); const n = (prompt('Название раскладки') || '').trim(); if (!n) return; if (layouts[n] && !confirm(`Раскладка «${n}» есть — заменить?`)) return; saveLay({ ...layouts, [n]: { scheme, slots: T.map(showSlot) } }); }}>+ сохранить текущую</div></div>`}</div>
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
      <input id="q" class="field" placeholder="поиск по имени" value=${q} onInput=${e => setQ(e.target.value)} />
      ${pinMenu}
      </div>
      <div id="tree">${(tree.nodes || []).filter(n => !n.ok || n.stale).map(n => html`<div class="nodebad" title=${n.error || ''}>⬡ узел ${n.name}: ${n.ok ? 'данные устарели (' + fmtIdle(n.age) + ')' : 'недоступен'}</div>`)}${tree.groups.map(g => {
        const real = g.name !== UNGROUPED;
        const its = g.items.filter(i => i.name.toLowerCase().includes(ql)); if (!its.length && (ql || !real)) return null;
        const col = collapsed.has(g.name) && !ql; const wait = g.items.filter(i => i.status === 'waiting_you').length, work = g.items.filter(i => i.status === 'working').length;
        const idx = real && gd ? gd.order.indexOf(g.name) : -1;
        return html`<div class=${'grp' + (dropOn === g.name ? ' over' : '')} onClick=${() => { const c = new Set(collapsed); c.has(g.name) ? c.delete(g.name) : c.add(g.name); go(scheme, T, c); }}
            onDragOver=${e => { if (gd) { e.preventDefault(); setDropOn(g.name); } }} onDragLeave=${() => setDropOn('')}
            onDrop=${e => { e.preventDefault(); setDropOn(''); setRowOver(null); const n = e.dataTransfer.getData('text/plain'); if (n && gd) moveAgent(n, real ? g.name : ''); }}><${Chev} open=${!col} /> ${g.name} · ${its.length}
            ${col && wait ? html`<span class="bd badge s-waiting_you">✋${wait}</span>` : null}${col && work ? html`<span class="bd badge s-working">🔨${work}</span>` : null}
            ${real && gd && html`<span class="gtools" onClick=${e => e.stopPropagation()}><span title="выше" onClick=${() => moveGroup(g.name, -1)}>↑</span><span title="ниже" onClick=${() => moveGroup(g.name, 1)}>↓</span><span title="переименовать" onClick=${() => renameGroup(g.name)}>✎</span><span title="удалить категорию" onClick=${() => deleteGroup(g.name)}>✕</span></span>`}</div>
          ${!col && its.map((i, ix) => html`<div class=${'it' + (allTabs.includes(i.name) ? ' open' : '') + (i.live === false ? ' off' : '') + (rowOver && rowOver.name === i.name ? (rowOver.after ? ' ins-after' : ' ins-before') : '')} draggable="true" onDragStart=${e => { e.dataTransfer.setData('text/plain', i.name); setTimeout(() => document.body.classList.add('dragging'), 0); }} onDragEnd=${() => { setRowOver(null); document.body.classList.remove('dragging'); }}
              onDragOver=${e => { if (!gd) return; e.preventDefault(); e.stopPropagation(); const r = e.currentTarget.getBoundingClientRect(); const after = e.clientY > r.top + r.height / 2; if (!rowOver || rowOver.name !== i.name || rowOver.after !== after) setRowOver({ name: i.name, after }); }}
              onDragLeave=${e => { if (!e.currentTarget.contains(e.relatedTarget)) setRowOver(o => (o && o.name === i.name ? null : o)); }}
              onDrop=${e => { if (!gd) return; e.preventDefault(); e.stopPropagation(); const after = rowOver && rowOver.name === i.name && rowOver.after; setRowOver(null); setDropOn(''); const n = e.dataTransfer.getData('text/plain'); if (!n || n === i.name) return; moveAgent(n, real ? g.name : '', after ? (its[ix + 1] ? its[ix + 1].name : null) : i.name); }}
              onClick=${e => { if (i.live === false) { openCard(i.name); return; } if (e.ctrlKey || e.shiftKey || e.metaKey) { const j = T.findIndex(S => S.tabs.includes(i.name)); if (j >= 0) closeTab(j, T[j].tabs.indexOf(i.name)); } else place(i.name); }}>
              <span class=${'dot ' + statusClass(i.status)} title=${statusLabel(i.status)}></span><span class="nm">${i.mark ? i.mark + ' ' : ''}${InboxMode({ i })}${i.name}</span>
              ${i.live === false ? html`<span class="play" title="поднять в один клик (tmux)" onClick=${e => { e.stopPropagation(); act('up', i.name, 'Поднять', '', false); }}>▶</span>`  : null}
              <${RowMenu} item=${i} cats=${gd ? gd.order : []} cur=${real ? g.name : ''} onMove=${moveAgent} onAct=${act} onCard=${() => openCard(i.name)} />

              <div class="mt">${i.live === false ? html`<span class="dim">не запущен${i.seen ? ' · был ' + fmtIdle(Math.round(Date.now() / 1000 - i.seen)) + ' назад' : ''}</span>` : html`${!i.remote && i.mux && i.mux !== 'tmux' ? html`<span class=${'mx badge ' + i.mux}>${i.mux}</span>` : null}${i.down ? html`<span class="mx stale badge" title="узел не отвечает; показан последний ответ">недоступен</span>` : null}${i.stale ? html`<span class="mx stale badge" title="узел давно не отвечал: данные устарели">устарело</span>` : null}<${Meta} i=${i} />${i.remote ? html`<span class="mx node" title=${'удалённый узел ' + i.node + (i.term || (i.ops || []).length ? '' : ', только чтение')}>⬡ ${i.node}</span>` : null}`}</div></div>`)}`;
      }) || null}${!tree.groups.length && html`<div class="grp">никого нет</div>`}
        <div class="grp addg" onClick=${addGroup}>+ новая категория</div></div></div>
    <div class=${'gutter' + (zen ? ' zen-hide' : '') + (sideCollapsed ? ' side-hide' : '')} title="потяните, чтобы изменить ширину списка" onPointerDown=${e => { const w0 = sideW; startDrag(e, dx => setSideW(clamp(w0 + dx, 200, 560))); }}></div>
    <div id="workarea"><div id="main" ref=${mainRef} style=${`grid-template-areas:${S.t};grid-template-columns:${cf.map(f => `minmax(0,${f}fr)`).join(' ')};grid-template-rows:${rf.map(f => `minmax(0,${f}fr)`).join(' ')}`}>
      ${T.map((S, idx) => html`<${Panel} key=${idx} idx=${idx} S=${S} by=${by} agents=${all} scheme=${scheme} active=${idx === active} onActive=${() => setActive(idx)}
        onTab=${m => go(scheme, T.map((x, k) => k === idx ? { ...x, a: m } : x))} onCloseTab=${m => closeTab(idx, m)} onPin=${n => go(scheme, T.map((x, k) => { if (k !== idx) return x; const p = x.p || []; return { ...x, p: p.includes(n) ? p.filter(q => q !== n) : [...p, n] }; }))}
        onInfoMode=${() => toggleMode(idx)} onTabInfo=${k => tabInfo(idx, k)} onCloseInfo=${() => closeInfo(idx)}
        infoOpen=${info.has(idx) || cards.has(cur(T[idx]))} infoMode=${info.has(idx)} cards=${cards}
        onDrop=${(n, near, after) => dropTab(idx, n, near, after)} onAdd=${n => addToSlot(idx, n)} />`)}
      ${bd.cols.map(b => html`<div key=${'c' + b.k + '_' + b.from} class="bgrip c" style=${`left:calc(${pos(cf, b.k)});top:calc(${off(rf, b.from)});height:calc(${span(rf, b.from, b.to)});width:${HW}px`} onPointerDown=${dragBorder('c', b.k)}></div>`)}
      ${bd.rows.map(b => html`<div key=${'r' + b.k + '_' + b.from} class="bgrip r" style=${`top:calc(${pos(rf, b.k)});left:calc(${off(cf, b.from)});width:calc(${span(cf, b.from, b.to)});height:${HW}px`} onPointerDown=${dragBorder('r', b.k)}></div>`)}</div>
</div>${zen && html`<button id="zen-exit" title="выйти из zen-режима (Esc)" onClick=${toggleZen}>⛶ выйти из zen</button>`}`;
}
