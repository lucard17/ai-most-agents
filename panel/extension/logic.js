// Pure helpers of the ai-most questions extension: which open question belongs to which browser tab.
// No chrome.* calls here — the module is plain ESM, so node runs it in panel/tests/test_extension.py.

export const PANEL_ORIGIN = "http://agents.localhost";

export function originOf(url) {
  try {
    return new URL(url).origin;
  } catch {
    return "";
  }
}

/** The same page: same origin and same path (query and hash ignored, a trailing slash ignored). */
export function samePage(a, b) {
  try {
    const x = new URL(a), y = new URL(b);
    return x.origin === y.origin && x.pathname.replace(/\/+$/, "") === y.pathname.replace(/\/+$/, "");
  } catch {
    return false;
  }
}

/** The tab of an ask: the tab opened on the ask's own link (exact), else a tab of the chat's origin (the chat client
 *  tab), else none. `tabs` — [{id, url, title, active, windowId}] as chrome.tabs.query returns them. */
export function findTab(ask, tabs) {
  if (!ask || !ask.link) return {tab: null, how: ""};
  const list = Array.isArray(tabs) ? tabs : [];
  const exact = list.find((t) => samePage(t.url || "", ask.link));
  if (exact) return {tab: exact, how: "exact"};
  const o = originOf(ask.link);
  if (!o) return {tab: null, how: ""};
  const same = list.filter((t) => originOf(t.url || "") === o);
  if (same.length) return {tab: same.find((t) => t.active) || same[0], how: "origin"};
  return {tab: null, how: ""};
}

/** The Workbench panel tab(s): the page that shows every open question. */
export function panelTabs(tabs) {
  return (Array.isArray(tabs) ? tabs : []).filter((t) =>
    originOf(t.url || "") === originOf(PANEL_ORIGIN) || (t.url || "").startsWith("http://127.0.0.1:8767/"));
}

/** Asks whose id was not seen before (a new question to notify about). */
export function newAsks(seenIds, asks) {
  const seen = new Set(seenIds || []);
  return (Array.isArray(asks) ? asks : []).filter((a) => a && a.q && !seen.has(a.q));
}

/** The origins a title mark needs permission for: the chat hosts of the open asks (the panel origin is granted by
 *  the manifest). */
export function markOrigins(asks) {
  const panel = originOf(PANEL_ORIGIN);
  const out = new Set();
  for (const a of Array.isArray(asks) ? asks : []) {
    const o = originOf(a && a.link);
    if (o && o !== panel) out.add(o + "/*");
  }
  return [...out].sort();
}

/** One line for a notification or the popup: "<role>: <title>". */
export function label(ask) {
  const role = ask && ask.role ? ask.role + ": " : "";
  return role + ((ask && (ask.title || ask.q)) || "");
}

/** The badge text of the action icon: the number of open questions ("" — none). */
export function badgeText(asks) {
  const n = (Array.isArray(asks) ? asks : []).filter((a) => a && a.q).length;
  return n ? (n > 99 ? "99+" : String(n)) : "";
}

/** Which tabs to mark, with how many questions: the panel tabs get every open question count; a tab that holds an
 *  ask (findTab) gets its count. -> [{tabId, n}] */
export function marks(asks, tabs) {
  const out = new Map();
  const list = Array.isArray(asks) ? asks : [];
  for (const t of panelTabs(tabs)) if (list.length) out.set(t.id, list.length);
  for (const a of list) {
    const hit = findTab(a, tabs).tab;
    if (hit) out.set(hit.id, (out.get(hit.id) || 0) + 1);
  }
  return [...out].map(([tabId, n]) => ({tabId, n}));
}

/** The address a notification click opens when there is no tab: the ask's link, else the panel. */
export function openUrl(ask) {
  return (ask && ask.link) || PANEL_ORIGIN + "/";
}
