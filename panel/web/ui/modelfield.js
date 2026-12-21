// Поля «провайдер» и «модель» — выпадающие списки. Модели — только выбранного провайдера (из /api/provider-models, MODELS);
// при смене провайдера модель — последняя выбранная для него (помнит браузер) или его модель по умолчанию (/api/provider-defaults);
// пункт «другая модель…» открывает текстовое поле: любое значение, подходящее под правило --model, допустимо (то же правило, что у сервера, collectors/actions.py MODEL_RE).
import { html } from '/ui/kit.js';
import { MODELS, DEFAULTS, PROVIDERS, IDENTITIES, LOADED } from '/ui/actions.js';
import { useState, useEffect } from 'preact/hooks';

export const MODEL_RE = /^[A-Za-z0-9~][A-Za-z0-9._/~:@+\[\]-]{0,100}$/;
export const MODEL_RULE = 'латинские буквы, цифры и . _ / ~ : @ + [ ] -, без пробелов, не длиннее 101 знака';
export const modelProblem = v => !v || MODEL_RE.test(v) ? '' : MODEL_RULE;
// модели провайдера; провайдер не выбран — все, без повторов
export const modelsOf = (provider, extra = []) => [...new Set([...extra, ...(provider ? (MODELS[provider] || []) : Object.values(MODELS).flat())].filter(Boolean))];
// модель по умолчанию у провайдера: из его профиля/объекта; запасной — первая из его списка
export const providerDefault = provider => DEFAULTS[provider] || (MODELS[provider] || [])[0] || '';
const CHOSEN = 'modelByProvider';                             // последняя выбранная модель каждого провайдера (в браузере)
const chosen = () => { try { const m = JSON.parse(localStorage.getItem(CHOSEN) || '{}'); return m && typeof m === 'object' && !Array.isArray(m) ? m : {}; } catch { return {}; } };
export const rememberModel = (provider, model) => {
  if (!provider || !model) return;
  try { const m = chosen(); m[provider] = model; localStorage.setItem(CHOSEN, JSON.stringify(m)); } catch { }
};
// модель при переключении на провайдера: последняя выбранная у него, если она в его списке, иначе его модель по умолчанию
export const modelForProvider = provider => {
  const last = chosen()[provider];
  return last && (MODELS[provider] || []).includes(last) ? last : providerDefault(provider);
};

// перерисовка, когда списки провайдеров и моделей пришли (они грузятся один раз при открытии страницы)
function useCatalog() {
  const [, tick] = useState(0);
  useEffect(() => { let on = true; LOADED.then(() => on && tick(n => n + 1)); return () => { on = false; }; }, []);
}

const OTHER = '\u0000other';

export function ProviderSelect({ id, value, onChange, empty = '', disabled = false, title = '', style = '' }) {
  useCatalog();
  const list = [...new Set([...(value ? [value] : []), ...PROVIDERS])];
  return html`<select class="field" id=${id} value=${value} disabled=${disabled} title=${title} style=${style} onChange=${e => onChange(e.target.value)}>
    ${empty ? html`<option value="">${empty}</option>` : null}${list.map(p => html`<option value=${p}>${p}</option>`)}</select>`;
}

// Учётка (обёртка с аккаунтом): пусто = «нет»; текущее значение всегда в списке
export function IdentitySelect({ id, value, onChange, disabled = false, title = '', style = '', choices = null, empty = 'нет' }) {
  useCatalog();
  const list = [...new Set([...(value ? [value] : []), ...(choices || IDENTITIES)])];
  return html`<select class="field" id=${id} value=${value || ''} disabled=${disabled} title=${title} style=${style} onChange=${e => onChange(e.target.value)}>
    <option value="">${empty}</option>${list.map(p => html`<option value=${p}>${p}</option>`)}</select>`;
}

function ModelSelect({ id, value, onInput, provider, extra, disabled, placeholder, title, style }) {
  useCatalog();
  const [other, setOther] = useState(false);
  const list = modelsOf(provider, extra);
  const mine = value && !list.includes(value);                    // значение не из списка провайдера — показываем его как есть
  const sel = other ? OTHER : value || '';
  return html`<span class="mf" style=${style}>
    <select class="field" id=${id} value=${sel} disabled=${disabled} title=${title} style="width:100%"
      onChange=${e => { const v = e.target.value; if (v === OTHER) { setOther(true); return; } setOther(false); if (v) rememberModel(provider, v); onInput(v); }}>
      <option value="">${placeholder || 'по умолчанию'}</option>
      ${mine && !other ? html`<option value=${value}>${value} · своя</option>` : null}
      ${list.map(m => html`<option value=${m}>${m}</option>`)}
      <option value=${OTHER}>другая модель…</option></select>
    ${other ? html`<input class="field" id=${id + '-other'} type="text" value=${value} disabled=${disabled} placeholder="имя модели" autocomplete="off" autofocus
      style="width:100%;margin-top:4px" onInput=${e => onInput(e.target.value.trim())} />` : null}</span>`;
}

export function ModelInput(props) { return html`<${ModelSelect} ...${props} />`; }
