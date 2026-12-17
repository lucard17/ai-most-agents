// Поле «модель»: текстовое поле со списком подсказок (datalist) моделей выбранного провайдера; любое значение, подходящее под правило --model, допустимо.
// Правило — то же, что у сервера (collectors/actions.py MODEL_RE). Списки берутся из /api/provider-models (MODELS), в коде их нет.
import { html } from '/ui/kit.js';
import { MODELS } from '/ui/actions.js';

export const MODEL_RE = /^[A-Za-z0-9~][A-Za-z0-9._/~:@+\[\]-]{0,100}$/;
export const MODEL_RULE = 'латинские буквы, цифры и . _ / ~ : @ + [ ] -, без пробелов, не длиннее 101 знака';
export const modelProblem = v => !v || MODEL_RE.test(v) ? '' : MODEL_RULE;
// модели провайдера; провайдер не выбран — все, без повторов
export const modelsOf = (provider, extra = []) => [...new Set([...extra, ...(provider ? (MODELS[provider] || []) : Object.values(MODELS).flat())].filter(Boolean))];

export function ModelInput({ id, value, onInput, provider = '', extra = [], disabled = false, placeholder = '', title = '', style = '' }) {
  const list = id + '-list';
  return html`<input id=${id} type="text" list=${list} value=${value} disabled=${disabled} placeholder=${placeholder} title=${title} style=${style} autocomplete="off" onInput=${e => onInput(e.target.value.trim())} />
    <datalist id=${list}>${modelsOf(provider, extra).map(m => html`<option value=${m}></option>`)}</datalist>`;
}
