// Ссылки в терминале слота: пути к файлам в ответе агента (абсолютные, ~/, ./ ../, относительные от cwd сессии, с :строка)
// и file:///… становятся кликабельными через registerLinkProvider xterm.js (ttyd). http(s):// остаются за WebLinksAddon ttyd.
// Чистые функции (findLinks, absPath) не трогают DOM — их гоняет node из panel/tests/test_web_static.py.

const SEG = '[A-Za-z0-9_.@+\\-\\u0400-\\u04FF]';
const EXT = 'md|markdown|txt|py|js|mjs|cjs|ts|tsx|jsx|json|jsonl|ya?ml|sh|bash|conf|cfg|ini|toml|html?|css|scss|sql|csv|tsv|xml|log|service|env|lock|go|rs|java|kt|c|h|cc|cpp|hpp|rb|php|vue|svelte|svg|png|jpe?g|gif|webp|pdf|zip|tgz|gz|tar|xz|whl|ipynb|patch|diff';
const B = '[\\s(\\[<{«"\'`=;,|]';
const LINE = '(?::(\\d+)(?::\\d+)?)?';

const PATTERNS = [
  { url: true, re: new RegExp('(?:' + B + '|^)((?:https?|file):\\/\\/[^\\s"\'<>`]+)', 'g') },
  { re: new RegExp('(?:' + B + '|^)(\\/(?:' + SEG + '+\\/)+' + SEG + '+)' + LINE, 'g') },
  { re: new RegExp('(?:' + B + '|^)(~\\/' + SEG + '+(?:\\/' + SEG + '+)*)' + LINE, 'g') },
  { re: new RegExp('(?:' + B + '|^)((?:\\.{1,2})\\/' + SEG + '+(?:\\/' + SEG + '+)*)' + LINE, 'g') },
  { re: new RegExp('(?:' + B + '|^)((?:' + SEG + '+\\/)+' + SEG + '+\\.(?:' + EXT + '))' + LINE, 'gi') },
  { re: new RegExp('(?:' + B + '|^)(' + SEG + '+\\.(?:' + EXT + '))' + LINE, 'gi') },
];

// Относительный путь от cwd сессии; абсолютный и ~/… — как есть. Пусто — cwd нет, относительный не разрешить.
export function absPath(cwd, p) {
  if (!p) return '';
  if (p.startsWith('/') || p.startsWith('~/')) return p;
  if (!cwd) return '';
  const out = [];
  for (const seg of (cwd + '/' + p).split('/')) { if (!seg || seg === '.') continue; if (seg === '..') out.pop(); else out.push(seg); }
  return '/' + out.join('/');
}

const trimTail = s => s.replace(/[.,;:!?]+$/, '');

// Кандидаты в ссылки строки терминала: [{start, end, path, line, raw}] (индексы — в строке), без пересечений.
export function findLinks(text, cwd = '') {
  if (!text) return [];
  const s = String(text);
  const urls = [], cands = [];
  for (const pat of PATTERNS) {
    const re = new RegExp(pat.re.source, pat.re.flags);
    let m;
    while ((m = re.exec(s))) {
      if (m[0] === '') { re.lastIndex++; continue; }
      const start = m.index + m[0].indexOf(m[1]);
      const end = start + m[1].length;
      let raw = m[1];
      if (pat.url) {
        if (/^https?:/i.test(raw)) { urls.push([start, end]); continue; }
        if (!/^file:\/\//i.test(raw)) continue;
        raw = trimTail(raw.slice(7)).replace(/^localhost(?=\/)/, '');
        if (!raw.startsWith('/')) continue;
        const lm = raw.match(/^(.*?):(\d+)(?::\d+)?$/);
        if (lm) raw = lm[1];
        cands.push({ start, end, path: raw, line: lm ? +lm[2] : 0, raw });
        continue;
      }
      let line = m[2] ? +m[2] : 0; const body = trimTail(raw);
      if (!body) continue;
      const path = absPath(cwd, body);
      if (!path) continue;
      const lead = start - m.index, dropped = raw.length - body.length;
      const span = m[0].length - lead - dropped;                   // путь + суффикс :строка — всё кликабельно
      cands.push({ start, end: start + span, path, line, raw: body });
    }
  }
  cands.sort((a, b) => a.start - b.start || (b.end - b.start) - (a.end - a.start));
  const out = [];
  const clash = (a, b) => a[0] < b[1] && b[0] < a[1];
  for (const c of cands) {
    const r = [c.start, c.end];
    if (urls.some(u => clash(u, r)) || out.some(o => clash([o.start, o.end], r))) continue;
    out.push(c);
  }
  return out;
}

// ── xterm link provider: строки буфера, возможно перенесённые, → диапазоны ячеек ────────────────────────────────
function windowed(buf, y0) {                         // y0 0-based; [склеенный текст, номер 0-based первой строки окна]
  let start = y0, end = y0, n = 0, s = '';
  const out = [];
  let line = buf.getLine(y0);
  if (!line) return ['', y0];
  const cur = line.translateToString(true);
  if (line.isWrapped && cur[0] !== ' ') {
    for (n = 0; (line = buf.getLine(--start)) && n < 2048; ) {
      s = line.translateToString(true); n += s.length; out.push(s);
      if (!(line.isWrapped && s.indexOf(' ') === -1)) break;
    }
    out.reverse();
  }
  out.push(cur);
  for (n = 0; (line = buf.getLine(++end)) && line.isWrapped && n < 2048; ) {
    s = line.translateToString(true); n += s.length; out.push(s);
    if (s.indexOf(' ') !== -1) break;
  }
  return [out.join(''), start];
}

function mapStrIdx(buf, lineIdx, col, left) {       // индекс в склеенной строке → [строка 0-based, колонка] (как в xterm LinkComputer)
  let y = lineIdx, x0 = col;
  const cell = buf.getNullCell();
  while (left) {
    const l = buf.getLine(y); if (!l) return [-1, -1];
    for (let x = x0; x < l.length; ++x) {
      l.getCell(x, cell);
      const ch = cell.getChars();
      if (cell.getWidth() && ((left -= (ch.length || 1)), x === l.length - 1 && ch === '')) {
        const nl = buf.getLine(y + 1);
        if (nl && nl.isWrapped) { nl.getCell(0, cell); if (cell.getWidth() === 2) left += 1; }
      }
      if (left < 0) return [y, x];
    }
    y++; x0 = 0;
  }
  return [y, x0];
}

export function computeLinks(term, y1, ctx) {        // y1 1-based, как даёт xterm; ctx: {cwd, onOpen}
  const buf = term && term.buffer && term.buffer.active;
  if (!buf) return [];
  const [text, start] = windowed(buf, y1 - 1);
  if (!text) return [];
  const out = [];
  for (const f of findLinks(text, (ctx && ctx.cwd) || '')) {
    const [t, o] = mapStrIdx(buf, start, 0, f.start);
    if (t === -1) continue;
    const [a, l] = mapStrIdx(buf, t, o, f.end - f.start);
    if (a === -1) continue;
    out.push({
      range: { start: { x: o + 1, y: t + 1 }, end: { x: l, y: a + 1 } },
      text: f.raw,
      activate: () => { if (ctx && ctx.onOpen) ctx.onOpen(f.path, f.line || 0); },
    });
  }
  return out;
}

// Зарегистрировать провайдера ссылок на терминале ttyd (window.term внутри iframe); get() → {cwd, onOpen}.
export function attachLinks(term, get) {
  if (!term || typeof term.registerLinkProvider !== 'function') return null;
  return term.registerLinkProvider({
    provideLinks(y, callback) {
      let links = [];
      try { links = computeLinks(term, y, get() || {}); } catch { links = []; }
      callback(links);
    },
  });
}

// ── http(s)-ссылки в панели: открывает не браузер страницы, а панель — POST /api/open (collectors/openlink.py):
// команда открытия из конфига (по умолчанию xdg-open → системный обработчик https, у l17 это browser-router с правилами).
export async function openLink(url) {
  if (!/^https?:/i.test(String(url || ''))) return false;
  try {
    const r = await fetch('/api/open', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ url: String(url) }) });
    return r.ok;
  } catch { return false; }
}

// ttyd открывает ссылку из терминала через window.open() (WebLinksAddon и OSC8 xterm): вызов без аргументов, затем
// location.href = URL. Подменяем window.open окна терминала: пустой вызов отдаёт приёмник с location.href, а вызов
// с URL уходит туда же — в /api/open. Повторный вызов — no-op (true, если подмена стоит).
export function routeWindowOpen(w) {
  try {
    if (!w) return false;
    if (w.__aiaOpenRouted) return true;
    w.open = function (url) {
      if (url) { openLink(String(url)); return null; }
      return { opener: null, location: { set href(u) { openLink(String(u)); }, get href() { return ''; } } };
    };
    w.__aiaOpenRouted = true;
    return true;
  } catch { return false; }
}
