// Sessions page: the state in the address (scheme, slots, collapsed categories, info windows, search, active slot, card period), slot-string codec, grid geometry.
import { dec, enc, parseHash, navigate } from '/ui/kit.js';

// Вкладка документа: токен в полосе слота — «doc~<base64url(путь)>» (алфавит без + ! * — безопасно для o= в адресе);
// подпись — имя файла. Токен живёт в `o=` как имя агента: ✕, перетаскивание, закрепление, раскладки, F5.
const DOC_P = 'doc~';
const b64u = s => { let b = ''; for (const c of new TextEncoder().encode(s)) b += String.fromCharCode(c); return btoa(b).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, ''); };
const unb64u = b => { try { const x = String(b || '').replace(/-/g, '+').replace(/_/g, '/'); return new TextDecoder().decode(Uint8Array.from(atob(x), c => c.charCodeAt(0))); } catch { return ''; } };
const docTok = p => DOC_P + b64u(String(p || ''));
const isDoc = t => typeof t === 'string' && t.startsWith(DOC_P);
const docPathOf = t => unb64u(String(t || '').slice(DOC_P.length));
const docLabel = t => { const p = docPathOf(t); return p.split('/').pop() || p; };

// Оверлей файла поверх терминала слота: `ov=<слот>.<исходник>.<строка>.<b64url путь>.<b64url агент>` в адресе (URL = состояние):
// клик по ссылке из терминала открывает файл поверх сессии, Esc/«Назад» убирает ov; перезагрузка/ссылка восстанавливает.
const ovTok = ({ slot = 0, src = 0, line = 0, path = '', agent = '' } = {}) => `${slot | 0}.${src ? 1 : 0}.${line | 0}.${b64u(String(path))}.${b64u(String(agent))}`;
const parseOv = s => {
  const p = String(s || '').split('.');
  if (p.length !== 5 || !/^\d+$/.test(p[0]) || !/^\d+$/.test(p[1]) || !/^\d+$/.test(p[2])) return null;
  const path = unb64u(p[3]), agent = unb64u(p[4]);
  return path ? { slot: +p[0], src: p[1] === '1' ? 1 : 0, line: +p[2], path, agent } : null;
};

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
  return { scheme, T, slots, collapsed, info, cards, limOpen: params.l === '1', zen: params.z === '1', sideCollapsed: params.sb === '1', topCollapsed: params.st === '1', card: params.a ? dec(params.a) : '', ov: parseOv(dec(params.ov || '')) };   // `a=<agent>` is only a link: it puts the agent into a slot and opens its own info; `l=1` — the limits block is open; `z=1` — zen mode (only the slots); `sb=1` — the side panel is collapsed to a strip; `st=1` — the sidetop module is collapsed to a compact row; `ov` — файл поверх терминала слота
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
  f: cd.map(enc).join(','), a: '', l: p.l || '', z: p.z || '', sb: p.sb || '', st: p.st || '', q: p.q || '', as: p.as || '', d: p.d || '', ag: p.ag || '', nw: p.nw || '',
  ov: p.ov || '', ct: on.length || cd.length ? p.ct || '' : '' }); };   // `ov` — открытый поверх терминала файл: переживает записи состояния (пока вкладка та же — его видно, Sessions закрывает при смене вкладки)   // the info tab (ct) lives while any info window is open; `l=1` (limits open), `z=1` (zen mode), `sb=1` (side panel collapsed), `st=1` (sidetop collapsed), `q` (search), `as` (active slot) and `d` (card period) and `ag` (the card's agent section is open) and `nw` (the new-agent form is open) survive every state write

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

// Последнее непустое состояние слотов — в localStorage: вкладка зависла или закрыта, адрес потерян — страница без параметров поднимает его сама.
const LAST = 'lastSessions';
const DROP_DELAY_MS = 200;
const loadLast = () => { try { const v = JSON.parse(localStorage.getItem(LAST) || 'null'); return v && typeof v.o === 'string' && v.o ? v : null; } catch { return null; } };

// Page state that is not a slot layout lives in the address too (the rule: URL = state): `q` — the category-list search,
// `as` — the active slot (omitted for the first), `d` — the period of the agent cards in days (omitted for 3).
// Writing it does not add a history entry (typing and clicking a slot are not steps to go back through).
export const KEEP = ['q', 'as', 'd'];
export function replaceParams(patch) {
  const { path, params } = parseHash(); const p = { ...params, ...patch };
  const qs = Object.entries(p).filter(([, v]) => v !== '' && v != null).map(([k, v]) => `${k}=${v}`).join('&');
  const to = '#' + path + (qs ? '?' + qs : ''); if (location.hash === to) return;
  history.replaceState(null, '', to); dispatchEvent(new HashChangeEvent('hashchange'));
}
export const readActive = (params, n) => Math.min(Math.max(0, parseInt(params.as, 10) || 0), Math.max(0, n - 1));
export const readQuery = params => params.q ? dec(params.q) : '';
export const setQuery = v => replaceParams({ q: v ? enc(v) : '' });
export const setActiveSlot = i => replaceParams({ as: i ? String(i) : '' });
export { DOC_P, b64u, unb64u, docTok, isDoc, docPathOf, docLabel, ovTok, parseOv, UNGROUPED, readState, parseSlot, showSlot, cur, writeState, gridOf, boundaries, PAD, GAP, HW, layOf, pad, LAST, DROP_DELAY_MS, loadLast };
