// Popup: the open questions with the tab that holds each one; a click focuses that tab (or opens the question's link).
// While the extension has permission for a chat origin, the tab holding a question gets "❓" in its title too.
async function state() {
  return chrome.runtime.sendMessage({type: "aimost-state"});
}

async function paint() {
  const list = document.getElementById("list");
  const perm = document.getElementById("perm");
  list.textContent = "";
  perm.textContent = "";
  let s;
  try {
    s = await state();
  } catch {
    s = {asks: [], origins: []};
  }
  const asks = (s && s.asks) || [];
  if (!asks.length) {
    const d = document.createElement("div");
    d.className = "empty";
    d.textContent = "Открытых вопросов нет.";
    list.append(d);
  }
  for (const a of asks) {
    const box = document.createElement("div");
    box.className = "ask";
    const t = document.createElement("div");
    t.className = "t";
    t.textContent = a.label;
    const w = document.createElement("div");
    w.className = "w";
    w.textContent = a.tabId != null ? (a.how === "exact" ? "Вкладка: " : "Вкладка чата: ") + a.tabTitle : "Вкладка не найдена";
    const b = document.createElement("button");
    b.textContent = a.tabId != null ? "К вкладке" : "Открыть";
    b.addEventListener("click", () => {
      if (a.tabId != null) chrome.runtime.sendMessage({type: "aimost-focus", tabId: a.tabId});
      else chrome.runtime.sendMessage({type: "aimost-open", url: a.url});
    });
    box.append(t, w, b);
    list.append(box);
  }
  const missing = [];
  for (const o of (s && s.origins) || []) {
    let has = false;
    try {
      has = await chrome.permissions.contains({origins: [o]});
    } catch {}
    if (!has) missing.push(o);
  }
  if (missing.length) {
    const b = document.createElement("button");
    b.textContent = "Разрешить пометку вкладок (❓ в заголовке)";
    b.addEventListener("click", async () => {
      try {
        if (await chrome.permissions.request({origins: missing})) {
          chrome.runtime.sendMessage({type: "aimost-repoll"});
          paint();
        }
      } catch {}
    });
    perm.append(b);
  }
}

document.getElementById("refresh").addEventListener("click", () => {
  chrome.runtime.sendMessage({type: "aimost-repoll"});
  setTimeout(paint, 200);
});
paint();
