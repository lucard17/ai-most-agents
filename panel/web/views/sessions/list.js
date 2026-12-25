// The category list: groups with their agents, drag-and-drop between categories, node warnings, «+ новая категория».
import { html, statusClass, statusLabel, fmtIdle, Chev } from '/ui/kit.js';
import { useState } from 'preact/hooks';
import { RowMenu } from '/views/sessions/card.js';
import { InboxMode, Meta } from '/views/sessions/meta.js';
import { UNGROUPED } from '/views/sessions/state.js';

// `ops` — the category operations of `useGroups`; `onCollapse(set)` writes the collapsed categories into the address.
export function AgentList({ tree, gd, ql, collapsed, allTabs, T, ops, onCollapse, act, openCard, place, closeTab }) {
  const { moveAgent, moveGroup, renameGroup, deleteGroup, addGroup } = ops;
  const [rowOver, setRowOver] = useState(null);              // над какой строкой агента тащат: {name, after} — линия до/после
  const [dropOn, setDropOn] = useState('');
  return html`<div id="tree">${(tree.nodes || []).filter(n => !n.ok || n.stale).map(n => html`<div class="nodebad" title=${n.error || ''}>⬡ узел ${n.name}: ${n.ok ? 'данные устарели (' + fmtIdle(n.age) + ')' : 'недоступен'}</div>`)}${tree.groups.map(g => {
        const real = g.name !== UNGROUPED;
        const its = g.items.filter(i => i.name.toLowerCase().includes(ql)); if (!its.length && (ql || !real)) return null;
        const col = collapsed.has(g.name) && !ql; const wait = g.items.filter(i => i.status === 'waiting_you').length, work = g.items.filter(i => i.status === 'working').length;
        const idx = real && gd ? gd.order.indexOf(g.name) : -1;
        return html`<div class=${'grp' + (dropOn === g.name ? ' over' : '')} onClick=${() => { const c = new Set(collapsed); c.has(g.name) ? c.delete(g.name) : c.add(g.name); onCollapse(c); }}
            onDragOver=${e => { if (gd) { e.preventDefault(); setDropOn(g.name); } }} onDragLeave=${() => setDropOn('')}
            onDrop=${e => { e.preventDefault(); setDropOn(''); setRowOver(null); const n = e.dataTransfer.getData('text/plain'); if (n && gd) moveAgent(n, real ? g.name : ''); }}><${Chev} open=${!col} /> ${g.name} · ${its.length}
            ${col && wait ? html`<span class="bd badge s-waiting_you">✋${wait}</span>` : null}${col && work ? html`<span class="bd badge s-working">🔨${work}</span>` : null}
            ${real && gd && html`<span class="gtools" onClick=${e => e.stopPropagation()}><span title="выше" onClick=${() => moveGroup(g.name, -1)}>↑</span><span title="ниже" onClick=${() => moveGroup(g.name, 1)}>↓</span><span title="переименовать" onClick=${() => renameGroup(g.name)}>✎</span><span title="удалить категорию" onClick=${() => deleteGroup(g.name)}>✕</span></span>`}</div>
          ${!col && its.map((i, ix) => html`<div class=${'it' + (allTabs.includes(i.name) ? ' open' : '') + (i.live === false ? ' off' : '') + (rowOver && rowOver.name === i.name ? (rowOver.after ? ' ins-after' : ' ins-before') : '')} draggable="true" onDragStart=${e => { e.dataTransfer.setData('text/plain', i.name); setTimeout(() => document.body.classList.add('dragging'), 0); }} onDragEnd=${() => { setRowOver(null); document.body.classList.remove('dragging'); }}
              onDragOver=${e => { if (!gd) return; e.preventDefault(); e.stopPropagation(); const r = e.currentTarget.getBoundingClientRect(); const after = e.clientY > r.top + r.height / 2; if (!rowOver || rowOver.name !== i.name || rowOver.after !== after) setRowOver({ name: i.name, after }); }}
              onDragLeave=${e => { if (!e.currentTarget.contains(e.relatedTarget)) setRowOver(o => (o && o.name === i.name ? null : o)); }}
              onDrop=${e => { if (!gd) return; e.preventDefault(); e.stopPropagation(); const after = rowOver && rowOver.name === i.name && rowOver.after; setRowOver(null); setDropOn(''); const n = e.dataTransfer.getData('text/plain'); if (!n || n === i.name) return; moveAgent(n, real ? g.name : '', after ? (its[ix + 1] ? its[ix + 1].name : null) : i.name); }}
              onClick=${e => { if (i.live === false) { openCard(i.name); return; } if (e.ctrlKey || e.shiftKey || e.metaKey) { const j = T.findIndex(S => S.tabs.includes(i.name)); if (j >= 0) closeTab(j, T[j].tabs.indexOf(i.name)); } else place(i.name); }}>
              <span class=${'dot ' + statusClass(i.status)} title=${statusLabel(i.status)}></span><span class="nm">${i.mark ? i.mark + ' ' : ''}${InboxMode({ i })}${i.name}</span>
              ${i.live === false ? html`<span class="play" title="поднять в один клик (tmux)" onClick=${e => { e.stopPropagation(); act('up', i.name, 'Поднять', '', false); }}>▶</span>`  : null}
              <${RowMenu} item=${i} cats=${gd ? gd.order : []} cur=${real ? g.name : ''} onMove=${moveAgent} onAct=${act} onCard=${() => openCard(i.name)} />

              <div class="mt">${i.live === false ? html`<span class="dim">не запущен${i.seen ? ' · был ' + fmtIdle(Math.round(Date.now() / 1000 - i.seen)) + ' назад' : ''}</span>` : html`${!i.remote && i.mux && i.mux !== 'tmux' ? html`<span class=${'mx badge ' + i.mux}>${i.mux}</span>` : null}${i.down ? html`<span class="mx stale badge" title="узел не отвечает; показан последний ответ">недоступен</span>` : null}${i.stale ? html`<span class="mx stale badge" title="узел давно не отвечал: данные устарели">устарело</span>` : null}<${Meta} i=${i} />${i.remote ? html`<span class="mx node" title=${'удалённый узел ' + i.node + (i.term || (i.ops || []).length ? '' : ', только чтение')}>⬡ ${i.node}</span>` : null}`}</div></div>`)}`;
      }) || null}${!tree.groups.length && html`<div class="grp">никого нет</div>`}
        <div class="grp addg" onClick=${addGroup}>+ новая категория</div></div>`;
}
