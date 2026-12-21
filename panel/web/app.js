// Каркас: боковая навигация + раздел по адресу #/раздел. Новый раздел = файл в views/ + строка в VIEWS.
import { render } from 'preact';
import { html, useRoute, navigate, useLocal, usePoll } from '/ui/kit.js';
import { useState, useEffect } from 'preact/hooks';
import { JobsBar } from '/ui/actions.js';
import { QuickAccess } from '/ui/quick.js';
import { Sessions } from '/views/sessions.js';
import { Attention } from '/views/attention.js';
import { Usage } from '/views/usage.js';
import { Builder } from '/views/builder.js';

const VIEWS = [
  { path: '/sessions', title: 'Сессии', ico: '🗂', comp: Sessions },
  { path: '/builder', title: 'Конструктор', ico: '🛠', comp: Builder },
  { path: '/usage', title: 'Расходы', ico: '📈', comp: Usage },
];

// значок: тот же, что favicon.svg; красная точка — кто-то ждёт человека (✋)
const ICON = dot => `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="14" fill="#1f1f1f"/><rect x="8" y="10" width="48" height="44" rx="6" fill="#181818" stroke="#0078d4" stroke-width="3"/><path d="M8 22h48" stroke="#0078d4" stroke-width="3"/><circle cx="16" cy="16" r="2.2" fill="#f14c4c"/><circle cx="23" cy="16" r="2.2" fill="#e5e510"/><circle cx="30" cy="16" r="2.2" fill="#23d18b"/><path d="M17 31l9 7-9 7" fill="none" stroke="#ccc" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/><path d="M31 46h14" stroke="#0078d4" stroke-width="4" stroke-linecap="round"/>${dot ? '<circle cx="52" cy="12" r="11" fill="#f14c4c" stroke="#1f1f1f" stroke-width="3"/>' : ''}</svg>`;

function App() {
  const route = useRoute();
  const [thin, setThin] = useLocal('ui.navThin', false);
  const [sub, setSub] = useState('');                         // что показывать в заголовке вкладки: имя сохранённого пресета / раздел
  const ag = usePoll('/api/agents', 5000, { agents: [] });
  const waiting = ag.agents.filter(a => a.status === 'ждёт вас').length;
  if (route.path === '/agent' && route.params.name) { navigate('/sessions', { s: '2h', a: route.params.name }); return null; }   // старые ссылки на карточку
  const modal = route.params.m === 'attention';
  const zen = route.path === '/sessions' && route.params.z === '1';
  const cur = VIEWS.find(v => v.path === route.path) || VIEWS[0];
  useEffect(() => {                                           // у каждой вкладки браузера свой заголовок: можно открыть несколько пресетов одновременно
    const part = cur.path === '/sessions' ? (sub || cur.title) : cur.title;
    document.title = `${waiting ? `(${waiting}✋) ` : ''}${part} · Workbench`;
    let l = document.querySelector('link[rel=icon]'); if (!l) { l = document.createElement('link'); l.rel = 'icon'; document.head.appendChild(l); }
    l.type = 'image/svg+xml'; l.href = 'data:image/svg+xml,' + encodeURIComponent(ICON(waiting > 0));
  }, [cur.path, sub, waiting]);
  return html`<div id="nav" class=${[thin && 'thin', zen && 'zen-hide'].filter(Boolean).join(' ')}><div class="brand"><img src="/favicon.svg" width="22" height="22" alt="" /><span class="tx">Workbench</span></div><a href="#" class=${modal ? 'on' : ''} title="Внимание" onClick=${e => { e.preventDefault(); navigate(route.path, { ...route.params, m: modal ? '' : 'attention' }); }}><span class="ic">✋</span><span class="tx"> Внимание</span>${waiting ? html`<span class="bd" style="background:#f14c4c;color:#fff">${waiting}</span>` : null}</a>${VIEWS.map(v => html`<a href=${'#' + v.path} class=${v === cur ? 'on' : ''} title=${v.title}><span class="ic">${v.ico}</span><span class="tx"> ${v.title}</span></a>`)}
      <div class="navtoggle" title=${thin ? 'развернуть меню' : 'свернуть меню'} onClick=${() => setThin(!thin)}>${thin ? '»' : '«'}</div></div>
    <div class="view"><${cur.comp} route=${route} onTitle=${setSub} /></div>
    <${JobsBar} />
    <${QuickAccess} route=${route} />
    ${modal ? html`<${Attention} onClose=${() => navigate(route.path, { ...route.params, m: '' })} />` : null}`;
}
render(html`<${App} />`, document.getElementById('app'));
