// Pure category operations: each takes the categories the server has now ({order, assign, rank}) and gives the next
// ones, or null when there is nothing to change. The page applies them to what the server returned a moment ago: its
// own copy may be stale (another tab, a script, the API), and the server refuses a save made on a stale rev (409).
// Only relative imports: a test runs this file under node.
import { keepHidden } from './rank.js';

// The same names the server takes (collectors/groups.py AGENT): a remote card is `name@node`, so «@» must pass, or its place is lost on every drag.
export const AGENT_NAME = /^[A-Za-z0-9._@-]{1,110}$/;

export function addGroup(gd, n) {
  if (!n || gd.order.includes(n)) return null;
  return { ...gd, order: [...gd.order, n] };
}

export function renameGroup(gd, old, n) {
  if (!n || n === old || gd.order.includes(n) || !gd.order.includes(old)) return null;
  return { order: gd.order.map(g => g === old ? n : g), assign: Object.fromEntries(Object.entries(gd.assign).map(([a, g]) => [a, g === old ? n : g])) };
}

export function deleteGroup(gd, g) {
  if (!gd.order.includes(g)) return null;
  return { order: gd.order.filter(x => x !== g), assign: Object.fromEntries(Object.entries(gd.assign).filter(([, x]) => x !== g)) };
}

export function moveGroup(gd, g, dir) {
  const o = gd.order.slice(), i = o.indexOf(g), j = i + dir;
  if (i < 0 || j < 0 || j >= o.length) return null;
  [o[i], o[j]] = [o[j], o[i]];
  return { ...gd, order: o };
}

// Куда поставить агента: категория g ('' — «Без категории») и место — перед агентом `before` (null — в конец категории).
// `all` — имена на экране в порядке дерева. names not on screen now (a slow/down remote node) keep their place.
export function moveAgent(gd, all, agent, g, before = null) {
  const assign = { ...gd.assign }; if (g) assign[agent] = g; else delete assign[agent];
  const cat = n => assign[n] && gd.order.includes(assign[n]) ? assign[n] : '';
  const names = all.filter(n => n !== agent && AGENT_NAME.test(n));   // вкладки вроде «Tab #1» — не агенты, сервер их не примет; порядок, который сейчас на экране
  let at = before && before !== agent ? names.indexOf(before) : -1;
  if (at < 0) { at = names.length; for (let k = 0; k < names.length; k++) if (cat(names[k]) === g) at = k + 1; }   // в конец своей категории
  if (at >= names.length && !names.some(n => cat(n) === g)) at = names.length;
  names.splice(at, 0, agent);
  return { order: gd.order, assign, rank: keepHidden(names, gd.rank) };
}
