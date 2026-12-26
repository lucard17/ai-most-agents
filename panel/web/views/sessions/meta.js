// Badges and the tab fields of an agent: provider, model, context, idle, inbox mode.
import { html, fmtIdle, statusLabel, navigate, parseHash } from '/ui/kit.js';
import { useState, useEffect } from 'preact/hooks';

// Что показывать на вкладке слота (хранится в браузере; по умолчанию всё). Меняется в меню правой кнопки по вкладке.
const TAB_FIELDS = [['provider', 'провайдер'], ['model', 'модель'], ['ctx', 'контекст %'], ['idle', 'время в статусе'], ['unread', 'непрочитанное']];
const readPrefs = () => { try { return JSON.parse(localStorage.getItem('tabShow') || '{}'); } catch { return {}; } };
let tabPrefs = readPrefs();
const setTabPref = (k, v) => { tabPrefs = { ...tabPrefs, [k]: v }; try { localStorage.setItem('tabShow', JSON.stringify(tabPrefs)); } catch { } dispatchEvent(new Event('tabprefs')); };
function useTabPrefs() { const [, tick] = useState(0); useEffect(() => { const f = () => tick(n => n + 1); addEventListener('tabprefs', f); return () => removeEventListener('tabprefs', f); }, []); return tabPrefs; }

// провайдер live-сессии: её AIA_LAUNCHER (`claude-go` → go, `claude-minimax` → minimax); пусто — обычный claude
const provOf = i => !i || i.launcher === undefined ? '' : ['mcode', 'codex'].includes(i.launcher) ? i.launcher : i.launcher ? i.launcher.replace('claude-', '') : 'claude';
const isExt = i => !!i && ['mcode', 'codex'].includes(i.launcher);
// ctx — отдельно: у вкладки он второй строкой под названием, в списке слева — в общем ряду
const Ctx = ({ i, show = {} }) => show.ctx !== false && i && i.ctx != null ? html`<span class=${'cx badge' + (i.ctx >= 85 ? ' c' : i.ctx >= 70 ? ' w' : '')} title="занято окна контекста, %">${i.ctx}%</span>` : null;
// режим ящика ai-most: эффективный cli|chat (inbox_mode), личный значение роли (auto/chat/cli) и источник
const inboxModeTip = i => 'режим ящика ai-most: ' + i.inbox_mode + (i.inbox_mode_value === 'auto' ? ' (auto → ' + i.inbox_mode + ')' : ' (личный ' + i.inbox_mode_value + ')') + ' · ' + (i.inbox_mode_src || '');
const InboxMode = ({ i, show = {} }) => i && i.inbox_mode ? html`<span class=${'ibm ic ' + i.inbox_mode + (i.inbox_mode_value === 'auto' ? ' auto' : '') + (show.unread !== false && i.unread ? ' hasub' : '')} title=${inboxModeTip(i)}>${i.inbox_mode === 'chat' ? '💬' : '⌨️'}${show.unread !== false && i.unread ? html`<span class="ubc" title=${'непрочитано в ящике: ' + i.unread}>${i.unread > 99 ? '99+' : i.unread}</span>` : null}</span>` : null;
// open questions of the agent to the owner (ai-most's registry): the badge opens them in Attention (`m=attention&q=…`)
const AskBadge = ({ i }) => i && i.asks ? html`<span class="askb badge" title=${'открытых вопросов агента: ' + i.asks} onClick=${e => { e.stopPropagation(); navigate('/sessions', { ...parseHash().params, m: 'attention' }); }}>❓ ${i.asks}</span>` : null;
function Meta({ i, show = {} }) {                                 // порядок бейджей: провайдер -> модель -> контекст -> прочее
  if (!i) return null;
  return html`${show.provider !== false && provOf(i) && html`<span class="lc" title="провайдер">${provOf(i)}</span>`}
    ${show.model !== false && i.model && html`<span class="ml" title="модель">${i.model}</span>`}
    ${Ctx({ i, show })}
    ${AskBadge({ i })}
    ${show.idle !== false && i.idle != null && html`<span title="с последнего изменения статуса">${fmtIdle(i.idle)}</span>`}`;
}

// подсказка по агенту: всё, что раньше занимало вторую строку
const tip = i => [statusLabel(i.status), i.detail, i.model, i.launcher && i.launcher.replace('claude-', ''), i.inbox_mode ? 'ящик: ' + i.inbox_mode : '', i.idle != null ? 'в этом статусе ' + fmtIdle(i.idle) : ''].filter(Boolean).join(' · ');
export { TAB_FIELDS, setTabPref, useTabPrefs, provOf, isExt, Ctx, InboxMode, Meta, tip };
