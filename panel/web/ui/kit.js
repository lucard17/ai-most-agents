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

// Опрос JSON-адреса раз в `ms` мс; пока вкладка браузера скрыта — не опрашивает.
export function usePoll(url, ms, initial = null) {
  const [v, set] = useState(initial);
  useEffect(() => {
    let dead = false;
    const go = async () => { if (document.hidden) return; try { const r = await fetch(url); if (!dead && r.ok) set(await r.json()); } catch { } };
    go(); const t = setInterval(go, ms); return () => { dead = true; clearInterval(t); };
  }, [url, ms]);
  return v;
}
export const post = (url, body) => fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
export const fmtIdle = s => s == null ? '' : s < 90 ? s + 'с' : s < 5400 ? Math.round(s / 60) + 'м' : s < 172800 ? Math.round(s / 3600) + 'ч' : Math.round(s / 86400) + 'д';
export const statusClass = s => 's-' + (s || '').replace(' ', '-');

// Подпись статуса для человека: в данных остаётся «простой» (ключ), на экране — «свободен»
export const statusLabel = s => s === 'простой' ? 'свободен' : s;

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
