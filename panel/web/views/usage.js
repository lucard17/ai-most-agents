// Раздел «Расходы»: готовый дашборд aia (ai-most-agents) внутри панели — его не дублируем, он и есть источник цифр.
import { html } from '/ui/kit.js';

export function Usage() {
  return html`<iframe class="term" src="http://usage.localhost/" title="Расход агентов (aia dashboard)"></iframe>`;
}
