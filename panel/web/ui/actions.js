// Действие над агентом: показ (dry) → подтверждение → выполнение. ask=false — без показа и вопроса (безопасное «поднять»).
import { post } from '/ui/kit.js';

export async function runAction(action, name, { label = action, provider = '', ask = true, onStart = () => { } } = {}) {
  try {
    if (ask) {
      const show = await (await post('/api/action', { action, name, provider, dry: true })).json();
      if (show.error) return { rc: 1, out: show.error };
      if (!confirm(`${label} «${name}»?\n\n${show.out || show.cmd}`)) return null;
    }
    onStart();
    return await (await post('/api/action', { action, name, provider, dry: false })).json();
  } catch (e) { return { rc: 1, out: 'ошибка запроса к панели' }; }
}
// алиасы из конфига aia (ключ providers); массив заполняется при загрузке страницы
export const PROVIDERS = ['claude'];
fetch('/api/providers').then(r => r.json()).then(l => { if (Array.isArray(l) && l.length) PROVIDERS.splice(0, PROVIDERS.length, ...l); }).catch(() => { });
// модели из профилей провайдеров: {алиас: [модель, …]}; объект заполняется при загрузке страницы
export const MODELS = {};
fetch('/api/provider-models').then(r => r.json()).then(m => { if (m && typeof m === 'object' && !Array.isArray(m)) Object.assign(MODELS, m); }).catch(() => { });
