// «Новый агент» (манифест): форма мастера `aia agent new`. Открыта ли она — в адресе: &nw=1. Отправка — POST /api/agent/create (ядро: agent_write.new, via=panel);
// ядро проверяет значения и коммитит само, его отказ (занято имя, значение похоже на секрет…) показывается как есть.
import { html, navigate, enc, post } from '/ui/kit.js';
import { useState } from 'preact/hooks';
import { Modal } from '/ui/modal.js';
import { ProviderSelect, ModelInput, modelProblem } from '/ui/modelfield.js';

const NAME_RE = /^[A-Za-z0-9][A-Za-z0-9._-]*$/;

export function NewAgent({ route }) {
  const [f, setF] = useState({ name: '', description: '', role: '', provider: '', model: '', place: '', state: '', sleep: '', plugins: '' });
  const [busy, setBusy] = useState(false); const [err, setErr] = useState('');
  const set = (k, v) => setF(x => ({ ...x, [k]: v }));
  const close = (extra = {}) => { const p = { ...route.params, ...extra }; delete p.nw; navigate('/sessions', p); };
  const plugins = {}; let plErr = '';
  for (const it of f.plugins.split(/\s+/).filter(Boolean)) {
    const m = /^(.+)=(on|off)$/.exec(it);
    if (m) plugins[m[1]] = m[2] === 'on'; else plErr = `«${it}»: нужно имя=on или имя=off`;
  }
  const problem = !NAME_RE.test(f.name) ? 'имя: латинские буквы, цифры и . _ -' : !f.description.trim() ? 'нужно описание — одна строка' : modelProblem(f.model) ? 'модель: ' + modelProblem(f.model) : plErr;
  const submit = async () => {
    if (busy || problem) return;
    setBusy(true); setErr('');
    try {
      const body = { name: f.name, description: f.description, role: f.role, place: f.place, state: f.state, sleep: f.sleep, provider: f.provider, model: f.model };
      if (Object.keys(plugins).length) body.plugins = plugins;
      const r = await post('/api/agent/create', body); const j = await r.json();
      if (!r.ok) setErr(j.error || 'не удалось создать агента');
      else close({ a: enc(f.name), ag: '1' });               // карточка нового агента с открытым разделом «Агент»
    } catch { setErr('ошибка запроса к панели'); }
    setBusy(false);
  };
  const row = (label, body) => html`<label style="display:block;margin-bottom:6px">${label}<br />${body}</label>`;
  const inp = (id, k, ph) => html`<input id=${id} class="field" style="width:100%" value=${f[k]} placeholder=${ph || ''} onInput=${e => set(k, e.target.value)} />`;
  return html`<${Modal} title="Новый агент" onClose=${() => close()} actions=${html`<button class="btn" id="na-cancel" onClick=${() => close()}>Отмена</button>
      <button class="btn" id="na-create" disabled=${busy || !!problem} onClick=${submit}>Создать</button>`}>
    ${row('Имя агента', inp('na-name', 'name', 'например, scratch'))}
    ${row('Что делает агент (одна строка)', inp('na-desc', 'description'))}
    ${row('Файл роли (путь к .md, можно пусто)', inp('na-role', 'role'))}
    ${row('Провайдер', html`<${ProviderSelect} id="na-provider" value=${f.provider} onChange=${v => set('provider', v)} empty="не задан" style="width:100%" />`)}
    ${row('Модель', html`<${ModelInput} id="na-model" value=${f.model} onInput=${v => set('model', v)} provider=${f.provider} placeholder="не задана" style="width:100%" />`)}
    ${row('Где живёт (local или имя хоста)', inp('na-place', 'place', 'local'))}
    ${row('Желаемое состояние', html`<select class="field" id="na-state" value=${f.state} onChange=${e => set('state', e.target.value)}>
      <option value="">не управляется</option><option value="running">работает</option><option value="asleep">спит</option><option value="off">выключен</option></select>`)}
    ${row('Сон ночью', html`<select class="field" id="na-sleep" value=${f.sleep} onChange=${e => set('sleep', e.target.value)}>
      <option value="">по умолчанию (спать)</option><option value="on">спать ночью</option><option value="off">не спать ночью</option></select>`)}
    ${row('Плагины (имя=on|off через пробел, можно пусто)', inp('na-plugins', 'plugins', 'superpowers@marketplace=off'))}
    ${problem && (f.name || f.description) ? html`<div class="dim warn" id="na-problem">${problem}</div>` : null}
    ${err ? html`<div class="bad" id="na-err">${err}</div>` : null}
    <div class="dim">Папка с манифестом создаётся и коммитится в репозитории агентов; сессия при этом не запускается.</div><//>`;
}
