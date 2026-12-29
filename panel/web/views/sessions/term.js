// The live terminal of a tmux window (ttyd behind /term/) and the pause while an agent moves between slots.
import { html, enc, isPaletteKey } from '/ui/kit.js';
import { useState, useEffect, useRef } from 'preact/hooks';
import { attachClipboard } from '/views/sessions/osc52.js';
import { attachLinks, routeWindowOpen } from '/views/sessions/links.js';

// Провайдеры (aia limits): строка подписки — общий кирпич /ui/limits.js (тот же вид в «Расходах»).
// Агент, переезжающий из слота в слот: пока старый терминал закрывает соединение, новый не открывается (иначе два клиента
// одного окна подключаются одновременно и спорят за размер — терминалы чернеют, страница виснет). Пауза — заглушка вместо iframe.
const held = new Set();
const HOLD_MS = 700;
const hold = name => { held.add(name); setTimeout(() => { held.delete(name); dispatchEvent(new Event('termhold')); }, HOLD_MS); };

// Живой терминал окна tmux (ttyd за /term/): ввод как в настоящем терминале; фокус — при наведении мыши.
// Ссылки-пути в выводе (cwd сессии — для относительных) кликаются в оверлей файла: onOpen(путь, строка).
function Term({ item, onEnter, active, cwd = '', onOpen }) {
  const [, tick] = useState(0); useEffect(() => { const h = () => tick(n => n + 1); addEventListener('termhold', h); return () => removeEventListener('termhold', h); }, []);
  const f = useRef(null); const enter = useRef(onEnter); enter.current = onEnter;
  const linkCtx = useRef({ cwd, onOpen }); linkCtx.current = { cwd, onOpen };
  // Клик/фокус внутри терминала (тот же origin — слушаем документ iframe) делает слот активным
  // Слот становится активным от нажатия мыши в терминале, а не от фокуса: ttyd сам хватает фокус при (пере)подключении — такой фокус
  // из неактивного слота сбрасываем, иначе ввод уходит в слот, который человек не выбирал (в том числе в тот, где tmux не открылся).
  const activeRef = useRef(active); activeRef.current = active;
  const hover = useRef(false);
  const watch = () => { try {
    const d = f.current.contentDocument; let down = 0;
    routeWindowOpen(f.current.contentWindow);   // ссылки терминала (ttyd window.open) → POST /api/open, а не браузер страницы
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
          attachClipboard(w, t);   // copy in the session (OSC 52) -> the desktop clipboard
          attachLinks(t, () => linkCtx.current);   // пути к файлам в выводе → оверлей поверх терминала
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

export { hold, Term };
