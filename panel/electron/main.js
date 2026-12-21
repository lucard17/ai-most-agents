// Workbench panel in its own window: a thin Electron shell around the local panel (http://agents.localhost/).
// What the wrapper adds to a browser tab: an app window with its own dock icon, a tray icon (show/hide, reload,
// open in browser, quit) and the global Ctrl+Alt+P — show the window and toggle the panel's quick-access palette.
// Closing the window hides it to the tray; "Выход" in the tray menu quits. Window bounds live in
// <userData>/window.json. `--hidden` (or AIA_PANEL_HIDDEN=1) starts in the tray; AIA_PANEL_SMOKE=1 loads the URL,
// prints one JSON line and quits (deploy/install-panel-electron.sh --check).
// Test: panel/tests/test_electron.py; live smoke: deploy/install-panel-electron.sh --check.
'use strict';

const { app, BrowserWindow, Menu, Tray, globalShortcut, nativeImage, screen, session, shell } = require('electron');
const fs = require('fs');
const path = require('path');

const APP_ID = 'ai-most-agents-panel';
const ENV_URL = process.env.AIA_PANEL_URL || '';
const PANEL_URL = ENV_URL || 'http://agents.localhost/';
const ICON = path.join(__dirname, 'assets', 'icon.png');
const TRAY_ICON = path.join(__dirname, 'assets', 'tray.png');
const SMOKE = process.env.AIA_PANEL_SMOKE === '1';
const HIDDEN = process.argv.includes('--hidden') || process.env.AIA_PANEL_HIDDEN === '1';
const ALLOWED_HOSTS = new Set(['agents.localhost', 'usage.localhost']);
try { ALLOWED_HOSTS.add(new URL(PANEL_URL).host); } catch { /* a bad AIA_PANEL_URL fails at load */ }

// The wrapper (deploy/install-panel-electron.sh) passes --ozone-platform=x11 when X is available: Electron 45
// otherwise picks native Wayland under a Wayland session, where the window has no X class for the .desktop entry and
// the global hotkey has no X grab. The flag must come on the command line, before Chromium starts.
app.setName(APP_ID);

let win = null;
let tray = null;
let quitting = false;
let shortcutOk = false;

function statePath() {
  return path.join(app.getPath('userData'), 'window.json');
}

function loadState() {
  try {
    const d = JSON.parse(fs.readFileSync(statePath(), 'utf8'));
    return d && typeof d === 'object' ? d : {};
  } catch {
    return {};
  }
}

function panelOrigin() {
  try { return new URL(PANEL_URL).origin; } catch { return ''; }
}

function onPanel(u) {
  try { return new URL(u).origin === panelOrigin(); } catch { return false; }
}

// The address is the page state (section, layout, open card — hash included): the app remembers the last one in
// window.json and reopens it. AIA_PANEL_URL (the wrapper/env) overrides the saved address and becomes it.
function startUrl(st) {
  if (ENV_URL) return PANEL_URL;
  return typeof st.url === 'string' && onPanel(st.url) ? st.url : PANEL_URL;
}

function saveState() {
  if (SMOKE || !win || win.isDestroyed()) return; // the smoke run must not touch the person's saved window/address
  const b = win.getNormalBounds();
  const s = { x: b.x, y: b.y, width: b.width, height: b.height, maximized: win.isMaximized() };
  const u = win.webContents.getURL();
  const saved = loadState();
  if (onPanel(u)) s.url = u;
  else if (typeof saved.url === 'string' && saved.url) s.url = saved.url;
  try {
    fs.mkdirSync(path.dirname(statePath()), { recursive: true });
    fs.writeFileSync(statePath(), JSON.stringify(s));
  } catch { /* bounds are a convenience: losing them must never break the close */ }
}

// A saved position is used only while its top-left corner is still on a connected display (a laptop docked to a
// monitor that is gone would otherwise open the window outside every screen).
function onSomeDisplay(s) {
  if (typeof s.x !== 'number' || typeof s.y !== 'number') return false;
  return screen.getAllDisplays().some((d) => {
    const a = d.workArea;
    return s.x >= a.x - 40 && s.y >= a.y - 40 && s.x + 120 <= a.x + a.width && s.y + 60 <= a.y + a.height;
  });
}

function allowed(u) {
  try { return ALLOWED_HOSTS.has(new URL(u).host); } catch { return false; }
}

function openExternal(u) {
  if (/^https?:/i.test(u)) shell.openExternal(u);
}

function showWindow() {
  if (!win || win.isDestroyed()) return;
  if (win.isMinimized()) win.restore();
  win.show();
  win.focus();
}

function toggleWindow() {
  if (!win || win.isDestroyed()) return;
  if (win.isVisible() && !win.isMinimized() && win.isFocused()) win.hide();
  else showWindow();
}

// Global Ctrl+Alt+P: reveal the window and press the panel's own quick-access hotkey in it (a KeyboardEvent on
// window — panel/web/ui/quick.js listens in the capture phase and does not check isTrusted).
function openPalette() {
  if (!win || win.isDestroyed()) return;
  showWindow();
  const js = "window.dispatchEvent(new KeyboardEvent('keydown',{key:'p',code:'KeyP',ctrlKey:true,altKey:true,bubbles:true}))";
  const send = () => {
    if (win && !win.isDestroyed()) win.webContents.executeJavaScript(js, true).catch(() => {});
  };
  if (win.webContents.isLoading()) win.webContents.once('did-finish-load', send);
  else send();
}

function buildMenu() {
  // The bar is hidden (autoHideMenuBar); the menu keeps the standard accelerators (copy/paste, reload, devtools, zoom).
  Menu.setApplicationMenu(Menu.buildFromTemplate([
    {
      label: 'Правка',
      submenu: [
        { role: 'undo' }, { role: 'redo' }, { type: 'separator' },
        { role: 'cut' }, { role: 'copy' }, { role: 'paste' }, { role: 'selectAll' },
      ],
    },
    {
      label: 'Вид',
      submenu: [
        { role: 'reload' }, { role: 'forceReload' }, { role: 'toggleDevTools' }, { type: 'separator' },
        { role: 'resetZoom' }, { role: 'zoomIn' }, { role: 'zoomOut' }, { type: 'separator' },
        { role: 'togglefullscreen' },
      ],
    },
  ]));
}

function createWindow() {
  const st = SMOKE ? {} : loadState();
  const opts = {
    width: st.width || 1500,
    height: st.height || 950,
    minWidth: 900,
    minHeight: 600,
    title: 'Workbench',
    icon: ICON,
    backgroundColor: '#181818',
    autoHideMenuBar: true,
    show: false,
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      spellcheck: false,
      backgroundThrottling: false, // the panel polls while hidden; a throttled timer would stall the tree and attention
    },
  };
  if (onSomeDisplay(st)) {
    opts.x = st.x;
    opts.y = st.y;
  }
  win = new BrowserWindow(opts);
  if (st.maximized) win.maximize();
  if (!SMOKE && !HIDDEN) win.once('ready-to-show', () => win.show());
  win.loadURL(startUrl(st));

  // Links to anywhere but the panel open in the browser; the app window stays on the panel (the usage dashboard
  // iframe is on usage.localhost and is allowed inside the page).
  win.webContents.setWindowOpenHandler(({ url }) => {
    openExternal(url);
    return { action: 'deny' };
  });
  win.webContents.on('will-navigate', (e, u) => {
    if (!allowed(u)) {
      e.preventDefault();
      openExternal(u);
    }
  });

  win.on('close', (e) => {
    if (!quitting) {
      e.preventDefault();
      saveState();
      win.hide();
    }
  });
  for (const ev of ['resize', 'move', 'maximize', 'unmaximize']) win.on(ev, saveState);

  win.webContents.on('did-finish-load', () => {
    if (!SMOKE) {
      saveState(); // the address is remembered as soon as the page is up, not only on close
      return;
    }
    process.stdout.write(JSON.stringify({
      smoke: true, url: win.webContents.getURL(), title: win.getTitle(), shortcut: shortcutOk,
    }) + '\n');
    setTimeout(() => { quitting = true; app.quit(); }, 300);
  });
  win.webContents.on('did-navigate', saveState);
  win.webContents.on('did-navigate-in-page', saveState); // hash/section/layout changes inside the page
  win.webContents.on('did-fail-load', (_e, code, desc, url, isMainFrame) => {
    if (!SMOKE || !isMainFrame) return;
    process.stdout.write(JSON.stringify({ smoke: true, error: desc, code, url }) + '\n');
    setTimeout(() => { quitting = true; app.quit(); }, 100);
  });
}

function createTray() {
  try {
    tray = new Tray(nativeImage.createFromPath(TRAY_ICON));
  } catch {
    return; // no tray host: the app window and the global hotkey still work
  }
  tray.setToolTip('Agents Panel');
  tray.setContextMenu(Menu.buildFromTemplate([
    { label: 'Показать / Скрыть', click: toggleWindow },
    { label: 'Палитра (Ctrl+Shift+P)', click: openPalette },
    { label: 'Открыть в браузере', click: () => openExternal(PANEL_URL) },
    { label: 'Перезагрузить', click: () => { if (win && !win.isDestroyed()) win.webContents.reload(); } },
    { type: 'separator' },
    { label: 'Выход', click: () => { quitting = true; app.quit(); } },
  ]));
  tray.on('click', toggleWindow);
}

// One instance: a second launch just reveals the window of the first.
if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on('second-instance', () => showWindow());
  app.on('before-quit', () => {
    quitting = true;
    saveState();
  });
  app.on('window-all-closed', () => { if (quitting) app.quit(); });
  app.on('will-quit', () => globalShortcut.unregisterAll());

  app.whenReady().then(() => {
    session.defaultSession.setPermissionRequestHandler((_wc, permission, cb) => {
      cb(['notifications', 'clipboard-read', 'clipboard-sanitized-write', 'fullscreen'].includes(permission));
    });
    buildMenu();
    createWindow();
    createTray();
    // The panel's own palette hotkey only works while the window has focus; the global grab makes it work from
    // anywhere. Ctrl+Shift+P is the usual one in the app window (no browser takes it there); Ctrl+Alt+P stays as the
    // universal one. Under native Wayland a global grab may be unavailable — registration then fails and the
    // in-window hotkey stays.
    try {
      const alt = globalShortcut.register('Control+Alt+P', openPalette);
      const shift = globalShortcut.register('Control+Shift+P', openPalette);
      shortcutOk = alt || shift;
    } catch {
      shortcutOk = false;
    }
  });
}
