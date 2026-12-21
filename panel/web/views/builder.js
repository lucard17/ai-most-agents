// Раздел «Конструктор»: форма «Новый агент». Адрес = состояние формы: #/builder?t=role|dir&r=<роль>&n=<имя>&d=<папка>&p=<провайдер>&i=<учётка>&mo=<модель>
// Два шага, как у действий над агентами: «Показать команду» (dry) → «Создать» (выполнение). Провайдер (p=) записывается в рецепт нового агента до запуска.
import { html, usePoll, navigate, dec, enc, post } from '/ui/kit.js';
import { ModelInput, ProviderSelect, IdentitySelect, modelProblem } from '/ui/modelfield.js';
import { useState, useEffect } from 'preact/hooks';

const NAME_RE = /^[a-z0-9][a-z0-9-]{0,59}$/;

export function Builder({ route }) {
  const p = route.params;
  const t = p.t === 'dir' ? 'dir' : 'role';
  const role = p.r ? dec(p.r) : '', name = p.n ? dec(p.n) : '', dir = p.d ? dec(p.d) : '', provider = p.p ? dec(p.p) : '', identity = p.i ? dec(p.i) : '', model = p.mo ? dec(p.mo) : '';
  const roles = usePoll('/api/roles', 60000, []);
  const ag = usePoll('/api/agents', 5000, { agents: [] });
  const taken = new Set(ag.agents.map(a => a.name));
  const [shown, setShown] = useState(null);                 // {cmd, out} — ответ dry; сбрасывается при любой правке формы
  const [res, setRes] = useState(null);                     // итог выполнения
  const [busy, setBusy] = useState(false);
  const key = [t, role, name, dir, provider, identity, model].join('\n');
  useEffect(() => { setShown(null); setRes(null); }, [key]);    // any change of the address (typing, back button, hand-edited URL) drops the shown command
  const set = (k, v) => navigate('/builder', { ...p, [k]: v === '' ? '' : enc(v) });
  const pickRole = r => {                                   // имя по умолчанию — первое свободное «роль-2», «роль-3»…
    let n = 2; while (taken.has(`${r}-${n}`)) n++;
    navigate('/builder', { ...p, r: enc(r), n: r ? enc(`${r}-${n}`) : '' });
  };
  const body = dry => ({ kind: t, role, name, dir, provider, identity, model, dry });
  const problem = modelProblem(model) ? 'модель: ' + modelProblem(model) : !NAME_RE.test(name) ? 'имя: строчные латинские буквы, цифры и дефис' : taken.has(name) ? `имя «${name}» занято` : t === 'role' && !role ? 'выберите роль' : t === 'dir' && !dir ? 'укажите папку' : '';
  const call = async dry => {
    setBusy(true);
    try {
      const req = dry ? body(true) : { ...shown.req, dry: false };      // «Создать» sends exactly what the dry step showed
      const r = await post('/api/agent/new', req); const j = await r.json();
      if (j.error) { setShown(null); setRes({ rc: 1, out: j.error }); } else if (dry) { setShown({ ...j, req }); setRes(null); } else { setRes(j); }
    } catch (e) { setRes({ rc: 1, out: 'ошибка запроса к панели' }); }
    setBusy(false);
  };
  useEffect(() => { if (res && res.rc === 0) { const to = setTimeout(() => navigate('/sessions', { s: '2h', o: enc(name) }), 1500); return () => clearTimeout(to); } }, [res]);
  const tab = (k, label) => html`<a href=${'#/builder?' + [`t=${k}`, p.r && `r=${p.r}`, p.n && `n=${p.n}`, p.d && `d=${p.d}`, p.p && `p=${p.p}`, p.i && `i=${p.i}`, p.mo && `mo=${p.mo}`].filter(Boolean).join('&')} class=${'tab' + (t === k ? ' on' : '')}>${label}</a>`;
  return html`<div class="page" style="padding:14px;overflow:auto;flex:1">
    <h3 style="margin:0 0 10px">Новый агент</h3>
    <div class="row" style="margin-bottom:10px">${tab('role', 'Из роли')}${tab('dir', 'В папке без роли')}</div>
    <div class="card" style="max-width:640px;gap:8px">
      ${t === 'role' ? html`<label>Роль<br />
        <select id="b-role" value=${role} onChange=${e => pickRole(e.target.value)} style="width:100%">
          <option value="">— выберите —</option>${roles.map(r => html`<option value=${r.name}>${r.name}${r.description ? ' — ' + r.description : ''}</option>`)}</select></label>
        <div class="dim">Роль сама знает свою папку. Начнётся новый разговор.</div>`
        : html`<label>Папка (существующая, можно с ~)<br /><input id="b-dir" class="field" value=${dir} onInput=${e => set('d', e.target.value)} style="width:100%" placeholder="~/p/project" /></label>`}
      <label>Провайдер<br />${ProviderSelect({ id: 'b-provider', value: provider, onChange: v => set('p', v), empty: 'по умолчанию (как у роли)', style: 'width:100%' })}</label>
      <label>Учётка<br />${IdentitySelect({ id: 'b-identity', value: identity, onChange: v => set('i', v), style: 'width:100%', empty: 'как у роли', title: 'аккаунт, под которым работает агент (обёртка запуска); пусто — как у роли' })}</label>
      <label>Модель<br />${ModelInput({ id: 'b-model', value: model, onInput: v => set('mo', v), provider, placeholder: 'по умолчанию (как у роли/провайдера)', title: 'модель (--model) для запуска; пусто — как у роли/провайдера; можно ввести свою', style: 'width:100%' })}</label>
      <label>Имя агента<br /><input id="b-name" class="field" value=${name} onInput=${e => set('n', e.target.value)} style="width:100%" placeholder="например, scratch" /></label>
      ${problem && (name || role || dir) ? html`<div class="dim warn" id="b-problem">${problem}</div>` : null}
      <div class="row"><button class="btn inline" id="b-show" disabled=${busy || !!problem} onClick=${() => call(true)}>Показать команду</button>
        ${shown ? html`<button class="btn inline" id="b-go" disabled=${busy || !!problem} onClick=${() => call(false)}>Создать</button>` : null}</div>
      ${shown ? html`<pre id="b-cmd" class="res" style="margin:0">${shown.out}</pre>` : null}
      ${res ? html`<pre id="b-res" class=${'res' + (res.rc ? ' bad' : '')} style="margin:0">${res.rc ? 'Не удалось' : 'Готово'}\n${(res.out || '').trim().slice(-600)}</pre>
        ${res.rc === 0 ? html`<a href=${'#/sessions?s=2h&o=' + enc(name)}>Открыть «${name}» в сессиях</a>` : null}` : null}
    </div></div>`;
}
