// Copy from the terminal to the desktop clipboard. A session with no desktop of its own (a remote node, a container) can only
// "copy" by sending OSC 52 (`ESC ] 52 ; <selection> ; <base64> BEL`): tmux does it for a mouse selection and `load-buffer -w`,
// Claude Code does it through tmux. The xterm.js inside ttyd has no handler for it and drops it, so the panel adds one.
const MAX = 4 * 1024 * 1024;   // base64 characters: a sane bound for one copy

// "c;aGk=" -> "hi"; null for anything that is not a write (a `?` query would hand the clipboard TO the session: never answered)
export function decodeOsc52(data) {
  const i = data.indexOf(';');
  if (i < 0) return null;
  const b64 = data.slice(i + 1);
  if (!b64 || b64 === '?' || b64.length > MAX) return null;
  try { return new TextDecoder().decode(Uint8Array.from(atob(b64), c => c.charCodeAt(0))); } catch { return null; }
}

// Write from the terminal's own window; the `copy` event is the fallback where the async API is missing or refuses.
function write(w, text) {
  const viaEvent = () => {
    const d = w.document, put = e => { e.clipboardData.setData('text/plain', text); e.preventDefault(); e.stopImmediatePropagation(); };
    d.addEventListener('copy', put, true);
    try { d.execCommand('copy'); } finally { d.removeEventListener('copy', put, true); }
  };
  if (w.navigator.clipboard) w.navigator.clipboard.writeText(text).catch(viaEvent); else viaEvent();
}

// `w` is the window of the ttyd iframe, `term` its xterm.js. Only the terminal the person is in may write: an agent working
// in another slot must not overwrite the clipboard behind their back.
export function attachClipboard(w, term) {
  term.parser.registerOscHandler(52, data => {
    const text = decodeOsc52(data);
    if (text && w.document.hasFocus()) write(w, text);
    return true;
  });
}
