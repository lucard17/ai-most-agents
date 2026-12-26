"""Copy from a session in a panel terminal: ttyd's xterm.js drops OSC 52, the panel's handler puts it on the clipboard."""
import base64
import json
import shutil
import subprocess
import unittest
from pathlib import Path

WEB = Path(__file__).resolve().parents[1] / "web"
SRC = WEB / "views" / "sessions" / "osc52.js"

# A fake terminal and window: the module is run as served, and what reaches the clipboard is recorded.
JS = r"""
const { attachClipboard } = await import('data:text/javascript;base64,' + process.argv[1]);
const b = s => Buffer.from(s).toString('base64');
const run = async (data, { focus = true, api = 'ok' } = {}) => {
  const got = []; let handler, onCopy;
  const document = {
    hasFocus: () => focus,
    addEventListener: (n, f) => { onCopy = f; }, removeEventListener: () => { onCopy = null; },
    execCommand: () => onCopy({ clipboardData: { setData: (t, v) => got.push(['event', v]) }, preventDefault() {}, stopImmediatePropagation() {} }),
  };
  const clipboard = api === 'none' ? undefined : { writeText: async v => { if (api === 'refused') throw new Error('no'); got.push(['api', v]); } };
  attachClipboard({ document, navigator: { clipboard } }, { parser: { registerOscHandler: (n, f) => { if (n === 52) handler = f; } } });
  const handled = handler(data);
  await new Promise(r => setTimeout(r, 0));
  return { handled, got };
};
console.log(JSON.stringify({
  app: await run('c;' + b('hello')),
  tmux: await run(';' + b('привет\nмир')),
  query: await run('c;?'),
  junk: await run('c;***'),
  background: await run('c;' + b('x'), { focus: false }),
  refused: await run('c;' + b('y'), { api: 'refused' }),
  noapi: await run('c;' + b('z'), { api: 'none' }),
}));
"""


class ClipboardTest(unittest.TestCase):
    def test_every_terminal_of_the_panel_gets_the_handler(self):
        js = (WEB / "views" / "sessions" / "term.js").read_text()
        self.assertIn("from '/views/sessions/osc52.js'", js)
        self.assertIn("attachClipboard(w, t)", js)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_osc52_reaches_the_clipboard(self):
        src = base64.b64encode(SRC.read_bytes()).decode()
        p = subprocess.run(["node", "--input-type=module", "-e", JS, src], capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        r = json.loads(p.stdout)
        self.assertEqual(r["app"]["got"], [["api", "hello"]])
        self.assertEqual(r["tmux"]["got"], [["api", "привет\nмир"]])          # tmux leaves the selection name empty
        for quiet in ("query", "junk", "background"):
            self.assertEqual(r[quiet], {"handled": True, "got": []}, quiet)
        self.assertEqual(r["refused"]["got"], [["event", "y"]])
        self.assertEqual(r["noapi"]["got"], [["event", "z"]])


if __name__ == "__main__":
    unittest.main()
