// Действие над агентом: показ (dry) → подтверждение → выполнение. ask=false — без показа и вопроса (безопасное «поднять»).
import { html, post, bump } from '/ui/kit.js';
import { dialogConfirm } from '/ui/dialog.js';
import { useState, useEffect } from 'preact/hooks';

// Ответ POST /api/action: долгое действие (поднять, перезапустить, закрыть) отвечает {job} — ждём результат у /api/job (прокси не держит запрос дольше минуты)
export async function finish(resp, maxMs = 300000) {
  const j = await resp.json();
  if (!j.job) return j;
  const end = Date.now() + maxMs;
  while (Date.now() < end) {
    await new Promise(r => setTimeout(r, 1500));
    const r = await fetch('/api/job?id=' + encodeURIComponent(j.job));
    if (!r.ok) return { rc: 1, out: 'задача потеряна: панель перезапускалась?' };
    const x = await r.json();
    if (x.done) { if (!x.rc) bump(['tree']); return x; }     // действие кончилось — перезапросить дерево сразу
  }
  return { rc: 1, out: 'не дождались ответа за 5 минут; смотри журнал действий' };
}

// Долгие действия идут в фоне и не держат страницу: каждое — строка в панели задач (JobsBar) внизу справа, её можно закрыть, а действие
// продолжится. Окна подтверждения закрываются в любой момент.
const JOBS = []; const subs = new Set(); let seq = 0;
const emit = () => subs.forEach(f => f());
export function track(label, promise) {
  const job = { id: ++seq, label, state: 'run', out: '' };
  JOBS.push(job); emit();
  return promise.then(r => r, () => ({ rc: 1, out: 'ошибка запроса к панели' })).then(r => {
    job.state = r && r.rc === 0 ? 'ok' : 'fail'; job.out = (r && (r.out || r.error)) || '';
    emit();
    if (job.state === 'ok') setTimeout(() => dismiss(job.id), 15000);
    return r;
  });
}
export function dismiss(id) { const i = JOBS.findIndex(j => j.id === id); if (i >= 0) { JOBS.splice(i, 1); emit(); } }
export function useJobs() {
  const [, tick] = useState(0);
  useEffect(() => { const f = () => tick(n => n + 1); subs.add(f); return () => subs.delete(f); }, []);
  return JOBS;
}
export function JobsBar() {
  const jobs = useJobs();
  if (!jobs.length) return null;
  return html`<div id="jobs">${jobs.map(j => html`<div class=${'job ' + j.state} key=${j.id}>
    <b>${j.state === 'run' ? '⏳' : j.state === 'ok' ? '✓' : '✗'} ${j.label}</b>
    ${j.state === 'run' ? html`<span class="dim"> выполняется…</span>` : j.out ? html`<pre>${j.out}</pre>` : null}
    ${j.state !== 'run' ? html`<button class="x" title="закрыть" onClick=${() => dismiss(j.id)}>×</button>` : null}</div>`)}</div>`;
}

// Спорный отказ aia — не тупик, а вопрос человеку (ask из /api/action): сессия уже жива — перезапустить?; не простаивает
// (идёт ход или ждёт ответа) — сделать всё равно (--force)? Обычный отказ возвращается как есть, без «подтвердить и упасть».
export async function runAction(action, name, { label = action, provider = '', model = '', ask = true, onStart = () => { } } = {}) {
  try {
    let act = action, extra = {}, what = label, asked = false;
    if (ask) {
      const dry = a => post('/api/action', { action: a, name, provider, model, dry: true }).then(r => r.json());
      let show = await dry(act);
      if (show.error) return { rc: 1, out: show.error };
      if (show.ask === 'restart') {                       // already live: an agreed «Запустить» becomes a restart
        if (!await dialogConfirm(`Сессия «${name}» уже запущена.\n\nПерезапустить её?`, { title: 'Уже запущена', ok: 'Перезапустить' })) return null;
        act = 'restart'; what = 'Перезапуск'; asked = true;
        show = await dry(act);
        if (show.error) return { rc: 1, out: show.error };
      }
      if (show.ask === 'force') {                         // not idle: the person's yes is what --force means
        if (!await dialogConfirm(`Сессия «${name}» не простаивает — может идти ход или ждать ответа.\n\nВсё равно ${act === 'close' ? 'закрыть' : 'перезапустить'}?`, { title: 'Занята', ok: act === 'close' ? 'Закрыть' : 'Перезапустить', danger: true })) return null;
        extra = { force: true }; asked = true;
      } else if (show.rc !== 0) {
        return show;
      }
      if (!asked && !await dialogConfirm(`${what} «${name}»?\n\n${show.out || show.cmd}`, { title: what, ok: what })) return null;
    }
    onStart();
    return await track(`${what} «${name}»`, finish(await post('/api/action', { action: act, name, provider, model, dry: false, ...extra })));
  } catch (e) { return { rc: 1, out: 'ошибка запроса к панели' }; }
}
// алиасы из конфига aia (ключ providers), модели провайдеров ({алиас: [модель, …]}) и их модели по умолчанию ({алиас: модель});
// заполняются при загрузке страницы, LOADED — когда они пришли (поля-списки перерисовываются по нему)
export const PROVIDERS = ['claude'];
export const MODELS = {};
export const DEFAULTS = {};
export const IDENTITIES = [];                                // имена учёток-обёрток (`aia.providers.identities`): исполняемые файлы с защищённым префиксом
export const LOADED = Promise.all([
  fetch('/api/providers').then(r => r.json()).then(l => { if (Array.isArray(l) && l.length) PROVIDERS.splice(0, PROVIDERS.length, ...l); }).catch(() => { }),
  fetch('/api/identities').then(r => r.json()).then(l => { if (Array.isArray(l)) IDENTITIES.splice(0, IDENTITIES.length, ...l); }).catch(() => { }),
  fetch('/api/provider-models').then(r => r.json()).then(m => { if (m && typeof m === 'object' && !Array.isArray(m)) Object.assign(MODELS, m); }).catch(() => { }),
  fetch('/api/provider-defaults').then(r => r.json()).then(m => { if (m && typeof m === 'object' && !Array.isArray(m)) Object.assign(DEFAULTS, m); }).catch(() => { }),
]);
