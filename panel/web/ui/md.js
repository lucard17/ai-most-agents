// Мини-markdown для вкладки/оверлея документа: сначала экранируем всё, затем заголовки, списки, цитаты, код, таблицы и ссылки.
// Относительные ссылки при известном пути документа (base) получают data-doc="<абсолютный путь>" (и data-line из #L<n>) — их ловит просмотрщик.
// Блок ```mermaid отдаётся как <pre class="md-mermaid"> — ui/mermaid.js рисует его схемой (лениво).
export const esc = s => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
const unent = s => s.replace(/&quot;/g, '"').replace(/&gt;/g, '>').replace(/&lt;/g, '<').replace(/&amp;/g, '&');

// Относительная ссылка → абсолютный путь (без #якоря и ?запроса): ../ и ./ от каталога документа.
export function resolve(base, href) {
  const clean = unent(href).split('#')[0].split('?')[0];
  if (!clean) return '';
  if (clean.startsWith('/')) return clean;
  const parts = String(base || '').split('/'); parts.pop();
  for (const seg of clean.split('/')) {
    if (!seg || seg === '.') continue;
    if (seg === '..') parts.pop(); else parts.push(seg);
  }
  return parts.join('/') || '/';
}

function inline(src, base) {
  const codes = [];
  let s = esc(src).replace(/`([^`]+)`/g, (_, c) => { codes.push(c); return '' + (codes.length - 1) + ''; });
  s = s.replace(/\[([^\]]+)\]\(([^)\s]+)(?:\s+&quot;[^&]*&quot;)?\)/g, (m, t, href) => {
    const h = unent(href);
    if (/^(https?:|mailto:)/i.test(h)) return `<a href="${esc(h)}" target="_blank" rel="noopener">${t}</a>`;
    if (h.startsWith('#') || !base) return t;
    const ln = h.match(/#L(\d+)$/);
    return `<a href="#" data-doc="${esc(resolve(base, h))}"${ln ? ` data-line="${ln[1]}"` : ''}>${t}</a>`;
  });
  s = s.replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>').replace(/__([^_]+)__/g, '<b>$1</b>')
    .replace(/~~([^~]+)~~/g, '<s>$1</s>')
    .replace(/(^|[^*])\*([^*\n]+)\*/g, '$1<i>$2</i>')
    .replace(/(^|[^\w])_([^_\n]+)_(?=$|[^\w])/g, '$1<i>$2</i>');
  return s.replace(/(\d+)/g, (_, i) => `<code>${codes[+i]}</code>`);
}

export function md(src, base = '') {
  const lines = String(src || '').replace(/\r\n?/g, '\n').split('\n');
  const out = []; const para = []; let i = 0;
  const flush = () => { if (para.length) { out.push(`<p>${inline(para.join(' '), base)}</p>`); para.length = 0; } };
  while (i < lines.length) {
    const ln = lines[i];
    if (/^\s*```/.test(ln)) {                                    // ограждённый код — как есть; ```mermaid — схема (ui/mermaid.js)
      flush(); const lang = ln.replace(/^\s*```/, '').trim().split(/\s+/)[0].toLowerCase(); const buf = []; i++;
      while (i < lines.length && !/^\s*```/.test(lines[i])) buf.push(lines[i++]);
      i++;
      out.push(lang === 'mermaid' ? `<pre class="md-mermaid">${esc(buf.join('\n'))}</pre>` : `<pre class="md-code"><code>${esc(buf.join('\n'))}</code></pre>`); continue;
    }
    const h = ln.match(/^(#{1,6})\s+(.*?)\s*#*\s*$/);
    if (h) { flush(); const n = h[1].length; out.push(`<h${n}>${inline(h[2], base)}</h${n}>`); i++; continue; }
    if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(ln)) { flush(); out.push('<hr />'); i++; continue; }
    if (/^\s*>/.test(ln)) {                                      // цитата — строки > подряд, внутри тот же markdown
      flush(); const buf = [];
      while (i < lines.length && /^\s*>/.test(lines[i])) buf.push(lines[i++].replace(/^\s*>\s?/, ''));
      out.push(`<blockquote>${md(buf.join('\n'), base)}</blockquote>`); continue;
    }
    if (/\|/.test(ln) && i + 1 < lines.length && /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(lines[i + 1])) {   // таблица GFM
      flush();
      const cells = r => r.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map(c => c.trim());
      const head = cells(lines[i]); i += 2; const rows = [];
      while (i < lines.length && lines[i].trim() && /\|/.test(lines[i])) rows.push(cells(lines[i++]));
      out.push(`<table class="md-tbl"><thead><tr>${head.map(c => `<th>${inline(c, base)}</th>`).join('')}</tr></thead><tbody>${rows.map(r => `<tr>${r.map(c => `<td>${inline(c, base)}</td>`).join('')}</tr>`).join('')}</tbody></table>`);
      continue;
    }
    const li = ln.match(/^(\s*)([-*+]|\d+[.)])\s+(.*)$/);
    if (li) {                                                    // список: простые пункты, продолжение строкой с отступом
      flush(); const ord = /\d/.test(li[2]); const items = [];
      while (i < lines.length) {
        const m = lines[i].match(/^(\s*)([-*+]|\d+[.)])\s+(.*)$/);
        if (m) { items.push(m[3]); i++; continue; }
        if (items.length && /^\s+\S/.test(lines[i]) && !/^\s*```/.test(lines[i])) { items[items.length - 1] += ' ' + lines[i].trim(); i++; continue; }
        break;
      }
      const it = t => inline(t.replace(/^\[ \]\s+/, '☐ ').replace(/^\[[xX]\]\s+/, '☑ '), base);
      out.push(`<${ord ? 'ol' : 'ul'}>${items.map(t => `<li>${it(t)}</li>`).join('')}</${ord ? 'ol' : 'ul'}>`); continue;
    }
    if (!ln.trim()) { flush(); i++; continue; }
    para.push(ln.trim()); i++;
  }
  flush();
  return out.join('\n');
}
