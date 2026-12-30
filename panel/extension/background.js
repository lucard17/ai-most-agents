// Service worker of the ai-most questions extension: polls the Workbench panel for open questions of agents,
// keeps the action badge, marks the tabs that hold them (content.js puts "❓" into the tab title), and notifies
// about a new question naming the tab (a click focuses that tab, else opens the question's link).
import {PANEL_ORIGIN, originOf, findTab, newAsks, label, badgeText, marks, markOrigins, openUrl} from "./logic.js";

const ASKS_URL = PANEL_ORIGIN + "/api/asks";
const POLL_MS = 2500;

let asks = [];
let notified = new Map();   // notification id -> {ask, tabId}
let marked = new Set();     // tab ids with the title mark on
let seen = [];
let inited = false;

async function fetchAsks() {
  const r = await fetch(ASKS_URL, {cache: "no-store"});
  if (!r.ok) throw new Error("HTTP " + r.status);
  const d = await r.json();
  const list = d && Array.isArray(d.asks) ? d.asks : [];
  return list.filter((a) => a && a.q && (a.state || "open") === "open");
}

async function canMark(url) {
  const o = originOf(url || "");
  if (!o) return false;
  try {
    return await chrome.permissions.contains({origins: [o + "/*"]});
  } catch {
    return false;
  }
}

async function sendMark(tab, n) {
  try {
    await chrome.scripting.executeScript({target: {tabId: tab.id}, files: ["content.js"]});
    await chrome.tabs.sendMessage(tab.id, {type: "aimost-mark", on: n > 0, n});
    return true;
  } catch {
    return false;
  }
}

async function applyMarks(tabs) {
  const wanted = new Map(marks(asks, tabs).map((m) => [m.tabId, m.n]));
  for (const t of tabs) {
    if (!t.id) continue;
    if (wanted.has(t.id) && (await canMark(t.url))) {
      if (await sendMark(t, wanted.get(t.id))) marked.add(t.id);
    }
  }
  for (const id of [...marked]) {
    if (!wanted.has(id)) {
      try {
        await chrome.tabs.sendMessage(id, {type: "aimost-mark", on: false, n: 0});
      } catch {}
      marked.delete(id);
    }
  }
}

async function notify(ask, tabs) {
  const hit = findTab(ask, tabs);
  const id = "ask-" + ask.q;
  notified.set(id, {ask, tabId: hit.tab ? hit.tab.id : null});
  const where = hit.tab
    ? (hit.how === "exact" ? "Вкладка: " : "Вкладка чата: ") + (hit.tab.title || hit.tab.url || "")
    : "Вкладка не найдена — открыть вопрос";
  try {
    await chrome.notifications.create(id, {
      type: "basic",
      iconUrl: chrome.runtime.getURL("icon.png"),
      title: "Вопрос от " + (ask.role || "агента"),
      message: label(ask) + "\n" + where,
      priority: 2,
      requireInteraction: true,
      buttons: hit.tab ? [{title: "К вкладке"}] : [{title: "Открыть"}],
    });
  } catch {}
}

async function focusTab(tabId) {
  try {
    const t = await chrome.tabs.get(tabId);
    if (t.windowId != null) await chrome.windows.update(t.windowId, {focused: true});
    await chrome.tabs.update(tabId, {active: true});
  } catch {}
}

async function activate(id) {
  const p = notified.get(id);
  if (!p) return;
  try {
    await chrome.notifications.clear(id);
  } catch {}
  if (p.tabId != null) await focusTab(p.tabId);
  else await chrome.tabs.create({url: openUrl(p.ask)});
}

chrome.notifications.onClicked.addListener(activate);
chrome.notifications.onButtonClicked.addListener(activate);

async function poll() {
  let list;
  try {
    list = await fetchAsks();
  } catch {
    return;   // panel down: keep the last state
  }
  const tabs = await chrome.tabs.query({});
  if (!inited) {
    const st = await chrome.storage.local.get({seen: null});
    inited = true;
    seen = Array.isArray(st.seen) ? st.seen : list.map((a) => a.q);
  }
  const fresh = newAsks(seen, list);
  asks = list;
  await chrome.action.setBadgeBackgroundColor({color: "#c0392b"});
  await chrome.action.setBadgeText({text: badgeText(asks)});
  await chrome.action.setTitle({title: asks.length ? "ai-most: открытых вопросов " + asks.length : "ai-most questions"});
  await applyMarks(tabs);
  const openIds = new Set(list.map((a) => a.q));
  for (const [id, p] of [...notified]) {
    if (!openIds.has(p.ask.q)) {
      try {
        await chrome.notifications.clear(id);
      } catch {}
      notified.delete(id);
    }
  }
  for (const a of fresh) {
    seen.push(a.q);
    await notify(a, tabs);
  }
  seen = seen.filter((q) => openIds.has(q));
  await chrome.storage.local.set({seen});
}

setInterval(poll, POLL_MS);
poll();

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (!msg || !msg.type) return;
  if (msg.type === "aimost-state") {
    (async () => {
      let tabs = [];
      try {
        tabs = await chrome.tabs.query({});
      } catch {}
      sendResponse({
        asks: asks.map((a) => {
          const hit = findTab(a, tabs);
          return {q: a.q, label: label(a), role: a.role || "", title: a.title || "", link: a.link || "",
                  tabId: hit.tab ? hit.tab.id : null, tabTitle: hit.tab ? (hit.tab.title || hit.tab.url || "") : "",
                  how: hit.how, url: openUrl(a)};
        }),
        origins: markOrigins(asks),
      });
    })();
    return true;
  }
  if (msg.type === "aimost-focus") {
    focusTab(msg.tabId);
  } else if (msg.type === "aimost-open") {
    chrome.tabs.create({url: msg.url});
  } else if (msg.type === "aimost-repoll") {
    poll();
  }
});
