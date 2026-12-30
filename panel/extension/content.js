// Marks the tab that holds an open question of an agent: "❓" (with the count) in front of the page title. Injected
// on demand by background.js only when the extension has permission for the page's origin.
(() => {
  const RE = /^❓(?:\s+\d+)?\s+/;
  let on = false, n = 0, base = null;

  function apply() {
    if (on) {
      if (base === null) base = document.title.replace(RE, "");
      document.title = "❓" + (n > 1 ? " " + n : "") + " " + base;
    } else {
      if (RE.test(document.title)) document.title = document.title.replace(RE, "");
      base = null;
    }
  }

  chrome.runtime.onMessage.addListener((msg) => {
    if (!msg || msg.type !== "aimost-mark") return;
    on = !!msg.on;
    n = msg.n || 0;
    if (on && base === null) base = document.title.replace(RE, "");
    apply();
  });

  // a page that rewrites its title (SPA routing, an unread counter) gets the mark back
  try {
    const title = document.querySelector("title") || document.head || document.documentElement;
    new MutationObserver(() => {
      if (!on) return;
      if (!RE.test(document.title)) {
        base = document.title;
        apply();
      }
    }).observe(title, {subtree: true, childList: true, characterData: true});
  } catch {}
})();
