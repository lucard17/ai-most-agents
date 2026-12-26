// Общие кирпичи: html-шаблон, роутер по адресу, опрос API. URL = состояние страницы.
import { h } from 'preact';
import { useState, useEffect } from 'preact/hooks';
import htm from 'htm';
export const html = htm.bind(h);

// Адрес: #/раздел?ключ=значение&… (значения — как в адресе, декодирует тот, кто их читает). Старый вид #s=…&o=… — это «Сессии».
export function parseHash(hash = location.hash) {
  let x = hash.replace(/^#/, ''); if (!x) x = '/sessions'; else if (!x.startsWith('/')) x = '/sessions?' + x;
  const [path, qs = ''] = x.split('?');
  const params = {}; for (const kv of qs.split('&')) { const i = kv.indexOf('='); if (i > 0) params[kv.slice(0, i)] = kv.slice(i + 1); }
  if (path === '/attention') return { path: '/sessions', params: { ...params, m: 'attention' } };   // «Внимание» — окно поверх, не раздел
  return { path: path || '/sessions', params };
}
export function navigate(path, params = {}) {
  if (params.m === undefined) params = { ...params, m: parseHash().params.m };   // открытое окно (m=…) переживает смену раздела; закрыть — m: ''
  const qs = Object.entries(params).filter(([, v]) => v !== '' && v != null).map(([k, v]) => `${k}=${v}`).join('&');
  const to = '#' + path + (qs ? '?' + qs : ''); if (location.hash !== to) location.hash = to;
}
export function useRoute() {
  const [r, set] = useState(parseHash());
  useEffect(() => { const f = () => set(parseHash()); addEventListener('hashchange', f); return () => removeEventListener('hashchange', f); }, []);
  return r;
}
export const dec = s => { try { return decodeURIComponent(s); } catch { return s; } };
export const enc = encodeURIComponent;

// ── События панели (SSE /api/events): один EventSource на страницу; push по темам, опрос — запасной путь.
// Темы: tree (дерево/агенты/карточки/внимание), limits, usage (расход), mode (режим ящика), layouts.
const EV = { es: null, open: false, subs: new Set(), state: new Set() };
// Адрес API → темы событий, которые его обновляют.
export function topicsFor(url) {
  if (!url) return [];
  const p = url.split('?')[0];
  if (p === '/api/tree' || p === '/api/agents' || p === '/api/agent' || p === '/api/agent/view' || p === '/api/groups' || p === '/api/provider-sessions') return ['tree'];
  if (p === '/api/attention') return ['tree', 'limits'];
  if (p === '/api/limits') return ['limits'];
  if (p === '/api/session-mode') return ['mode'];
  if (p === '/api/layouts') return ['layouts'];
  if (p === '/api/role' || p === '/api/deepseek' || p === '/api/models' || p.startsWith('/api/usage')) return ['usage', 'limits'];
  return [];
}
function evFire(topics) { for (const s of [...EV.subs]) if (s.topics.some(t => topics.includes(t))) { try { s.fn(); } catch { } } }
function evState() { for (const f of [...EV.state]) { try { f(); } catch { } } }
function evEnsure() {
  if (EV.es || typeof EventSource === 'undefined') return;
  try { EV.es = new EventSource('/api/events'); } catch { EV.es = null; return; }
  EV.es.addEventListener('open', () => { EV.open = true; evState(); });
  EV.es.addEventListener('error', () => { EV.open = false; evState(); });
  EV.es.addEventListener('change', e => { let d; try { d = JSON.parse(e.data); } catch { return; } const ts = d && Array.isArray(d.topics) ? d.topics : []; if (ts.length) evFire(ts); });
}
// Подписаться на темы: fn() — перезапросить свой адрес; onState() — состояние потока сменилось (открылся/упал).
export function watchTopics(topics, fn, onState) {
  const s = { topics: topics || [], fn };
  EV.subs.add(s); if (onState) EV.state.add(onState);
  evEnsure();
  return () => { EV.subs.delete(s); if (onState) EV.state.delete(onState); };
}
// Локальный толчок после действия: затронутые адреса перезапрашиваются сразу, не дожидаясь события с сервера.
export const bump = topics => evFire(topics || ['tree']);
const POST_TOPICS = url => url === '/api/session-mode' ? ['mode', 'tree'] : url === '/api/layouts' ? ['layouts']
  : (url === '/api/action' || url === '/api/agent/new' || url === '/api/agent/set' || url === '/api/agent/adopt' || url === '/api/agent/create' || url === '/api/groups') ? ['tree'] : [];

// Опрос JSON-адреса: сразу по событию своей темы (SSE), а таймер — запасной путь (частый, пока поток закрыт;
// редкий, пока открыт); пока вкладка браузера скрыта — в сеть не ходит.
export function usePoll(url, ms, initial = null) {
  const [v, set] = useState(initial);
  useEffect(() => {
    if (!url) return;
    let dead = false, busy = false, again = false, timer = null;
    const go = async () => {
      if (document.hidden) return;
      if (busy) { again = true; return; }
      busy = true;
      try { const r = await fetch(url); if (!dead && r.ok) set(await r.json()); } catch { } finally {
        busy = false;
        if (again && !dead) { again = false; go(); }
      }
    };
    const topics = topicsFor(url);
    const arm = () => {
      if (dead) return;
      clearTimeout(timer);
      const slow = topics.length && EV.open;           // поток открыт — таймер только страховка от пропущенных событий
      timer = setTimeout(async () => { await go(); arm(); }, slow ? Math.max(ms, 30000) : ms);
    };
    const state = () => { go(); arm(); };
    const off = topics.length ? watchTopics(topics, go, state) : null;
    go(); arm();
    const vis = () => { if (!document.hidden) go(); };
    document.addEventListener('visibilitychange', vis);
    return () => { dead = true; clearTimeout(timer); document.removeEventListener('visibilitychange', vis); if (off) off(); };
  }, [url, ms]);
  return v;
}
export const post = async (url, body) => {
  const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  if (r.ok) bump(POST_TOPICS(url));                    // оптимистично: сразу перезапросить затронутое, не ждя события сервера
  return r;
};
export const fmtIdle = s => s == null ? '' : s < 90 ? s + 'с' : s < 5400 ? Math.round(s / 60) + 'м' : s < 172800 ? Math.round(s / 3600) + 'ч' : Math.round(s / 86400) + 'д';
// Статус в данных — код (working, waiting_you, idle, waiting_others, stopped, unknown); русский текст — только здесь.
export const STATUS_TEXT = { working: 'работает', waiting_you: 'ждёт вас', idle: 'свободен', waiting_others: 'ждёт других', stopped: 'не запущен', unknown: '—' };
export const statusClass = s => 's-' + (s || 'unknown');
export const statusLabel = s => STATUS_TEXT[s] || STATUS_TEXT.unknown;

// Клавиша палитры быстрого доступа: в окне приложения (Electron) — Ctrl+Shift+P (браузер её там не забирает),
// в браузере — Ctrl+Alt+P (Firefox держит Ctrl+Shift+P за новым приватным окном и странице его не отдаёт,
// поэтому в Firefox/Ctrl+Shift+P до страницы не доходит). Ctrl+Alt+P работает всегда.
export const IS_ELECTRON = typeof navigator !== 'undefined' && /Electron\//.test(navigator.userAgent || '');
export const isPaletteKey = e => {
  if (!e || !e.ctrlKey || e.metaKey) return false;
  const alt = e.altKey && !e.shiftKey;
  const shift = IS_ELECTRON && e.shiftKey && !e.altKey;
  return (alt || shift) && (e.code === 'KeyP' || (e.key && e.key.toLowerCase() === 'p'));
};

// Настройка интерфейса (ширины, свёрнутость) — в localStorage браузера; состояние страницы (что открыто) остаётся в адресе.
export function useLocal(key, init) {
  const [v, set] = useState(() => { try { const x = localStorage.getItem(key); return x == null ? init : JSON.parse(x); } catch { return init; } });
  const put = n => { set(n); try { localStorage.setItem(key, JSON.stringify(n)); } catch { } };
  return [v, put];
}
// Перетаскивание границы: onMove(dx, dy) — смещение в пикселях от начала жеста. Пока тянем, терминалы (iframe) не перехватывают мышь.
export function startDrag(e, onMove, onEnd) {
  e.preventDefault(); const x0 = e.clientX, y0 = e.clientY; document.body.classList.add('dragging');
  const mv = ev => onMove(ev.clientX - x0, ev.clientY - y0);
  const up = () => { removeEventListener('pointermove', mv); removeEventListener('pointerup', up); document.body.classList.remove('dragging'); if (onEnd) onEnd(); };
  addEventListener('pointermove', mv); addEventListener('pointerup', up);
}
export const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
// Раскрывающийся шеврон (svg): open — повёрнут вниз, иначе вправо. Один значок на все раскрывающиеся блоки.
export const Chev = ({ open }) => html`<svg class=${'chev' + (open ? ' open' : '')} viewBox="0 0 16 16" aria-hidden="true"><path d="M6 3.5 10.5 8 6 12.5" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
