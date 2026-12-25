// The «⋯» menu of an agent row: actions depend on the state (not running / live / remote / other harness).
import { html, enc, clamp } from '/ui/kit.js';
import { useState, useEffect, useRef, useLayoutEffect } from 'preact/hooks';
import { PROVIDERS } from '/ui/actions.js';
import { isExt } from '/views/sessions/meta.js';

export function RowMenu({ item, cats = [], cur = '', onMove, onAct, onCard }) {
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
