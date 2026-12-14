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
export const PROVIDERS = ['claude', 'go', 'tesla', 'flash', 'kodik', 'local'];
