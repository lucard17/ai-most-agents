# ai-most questions — Chrome extension: which tab holds an open question

A tiny Manifest V3 extension (loaded unpacked) for the person's browser. It polls the Workbench panel for open
questions of agents (`GET http://agents.localhost/api/asks`) and shows **which browser tab** holds one:

- the toolbar icon gets a red badge with the number of open questions;
- a tab that holds a question is marked with "❓" in front of its title (once the extension is allowed to touch that
  chat's pages — the popup offers the permission);
- a new question raises a desktop notification naming the tab; a click ("К вкладке") focuses that tab, or opens the
  question's link when no tab has it;
- the popup lists the open questions with their tabs.

The Workbench panel tab itself already shows `(N✋)` in its title and a red dot on its favicon (`panel/web/app.js`);
the extension adds the same mark to the other tabs and tells which one is meant.

## Install

1. `chrome://extensions` → Developer mode → **Load unpacked** → pick this folder (`panel/extension`).
2. Open the Workbench panel (`http://agents.localhost`) once — the extension polls it in the background.
3. Open the popup on a question and press **«Разрешить пометку вкладок»** if you want the "❓" title mark in the chat
   tab (Chrome asks for access to that chat origin only; without it the notification and the «К вкладке» button still
   work — the `tabs` permission lets the extension read tab titles and focus tabs).

## Files

- `manifest.json` — MV3: `tabs`, `notifications`, `storage`, `scripting`; host access to `agents.localhost` and
  `127.0.0.1:8767`; chat origins are requested on demand (`optional_host_permissions`).
- `logic.js` — pure matching: an ask → its tab (the tab on the ask's link, else a tab of the chat's origin), panel tabs,
  new asks, the badge text, marks. Run by node in `panel/tests/test_extension.py`.
- `background.js` — the service worker: polls `/api/asks` every 2.5 s, keeps the badge, marks tabs, notifies.
- `content.js` — puts "❓" (and the count) into `document.title` of a question tab and keeps it across the page's own
  title changes.
- `popup.html` / `popup.js` — the list of open questions with their tabs, the permission button, focus/open.

The extension never sends anything outside the machine, never reads message text: it only calls the panel's local
`/api/asks` and uses the question's title, role and link. No host names are hardcoded except `agents.localhost`.
