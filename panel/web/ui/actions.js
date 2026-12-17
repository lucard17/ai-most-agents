// Действие над агентом: показ (dry) → подтверждение → выполнение. ask=false — без показа и вопроса (безопасное «поднять»).
import { post } from '/ui/kit.js';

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
    if (x.done) return x;
  }
  return { rc: 1, out: 'не дождались ответа за 5 минут; смотри журнал действий' };
}

export async function runAction(action, name, { label = action, provider = '', ask = true, onStart = () => { } } = {}) {
  try {
    if (ask) {
      const show = await (await post('/api/action', { action, name, provider, dry: true })).json();
      if (show.error) return { rc: 1, out: show.error };
      if (!confirm(`${label} «${name}»?\n\n${show.out || show.cmd}`)) return null;
    }
    onStart();
    return await finish(await post('/api/action', { action, name, provider, dry: false }));
  } catch (e) { return { rc: 1, out: 'ошибка запроса к панели' }; }
}
// алиасы из конфига aia (ключ providers) и модели из профилей провайдеров ({алиас: [модель, …]}); заполняются при загрузке страницы,
// LOADED — когда они пришли (поля-списки перерисовываются по нему)
export const PROVIDERS = ['claude'];
export const MODELS = {};
export const LOADED = Promise.all([
  fetch('/api/providers').then(r => r.json()).then(l => { if (Array.isArray(l) && l.length) PROVIDERS.splice(0, PROVIDERS.length, ...l); }).catch(() => { }),
  fetch('/api/provider-models').then(r => r.json()).then(m => { if (m && typeof m === 'object' && !Array.isArray(m)) Object.assign(MODELS, m); }).catch(() => { }),
]);
