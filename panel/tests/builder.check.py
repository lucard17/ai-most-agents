# Live check of «Конструктор»: opens #/builder in headless Chrome against a private panel server (empty HOME, own port),
# fills the directory form and asserts the URL state and the dry command. The confirm step («Создать») is never pressed.
# Run: python3 panel/tests/builder.check.py     (needs google-chrome and the `websockets` package)
import json, os, shutil, subprocess, sys, tempfile, time, urllib.request
from websockets.sync.client import connect

HERE = os.path.dirname(os.path.abspath(__file__))
SERVER = os.path.join(HERE, "..", "server.py")
PORT, DEBUG = 8794, 9338
home = tempfile.mkdtemp()
work = tempfile.mkdtemp()
prof = tempfile.mkdtemp()
name = "chk-%d" % (time.time() % 100000)
srv = subprocess.Popen([sys.executable, SERVER, str(PORT)], env=dict(os.environ, HOME=home), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
ch = subprocess.Popen(["google-chrome", "--headless=new", "--no-sandbox", "--no-proxy-server", "--remote-debugging-port=%d" % DEBUG, "--user-data-dir=" + prof, "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
ok = True


def check(what, got, want):
    global ok
    good = got == want
    ok &= good
    print("ok  " if good else "FAIL", what, "" if good else "got %r want %r" % (got, want))


try:
    for _ in range(40):
        try:
            urllib.request.urlopen("http://localhost:%d/api/roles" % PORT, timeout=1)
            break
        except Exception:
            time.sleep(0.5)
    tabs = []
    for _ in range(20):
        try:
            tabs = json.load(urllib.request.urlopen("http://127.0.0.1:%d/json" % DEBUG))
            break
        except Exception:
            time.sleep(0.5)
    ws = connect([t for t in tabs if t["type"] == "page"][0]["webSocketDebuggerUrl"])
    i = 0

    def c(m, **p):
        global i
        i += 1
        ws.send(json.dumps({"id": i, "method": m, "params": p}))
        while True:
            r = json.loads(ws.recv())
            if r.get("id") == i:
                return r

    def ev(x):
        return c("Runtime.evaluate", expression=x, returnByValue=True, awaitPromise=True)["result"]["result"].get("value")

    def fill(sel, val):                      # a real input event, so the page's handler (and the URL) see it
        ev("(()=>{const e=document.querySelector(%s);const s=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set;s.call(e,%s);e.dispatchEvent(new Event('input',{bubbles:true}))})()" % (json.dumps(sel), json.dumps(val)))

    def wait(expr, t=8):
        end = time.time() + t
        while time.time() < end:
            if ev(expr):
                return True
            time.sleep(0.2)
        return False

    c("Page.navigate", url="http://localhost:%d/#/builder?t=dir" % PORT)
    check("form is drawn", wait("!!document.querySelector('#b-dir')"), True)
    check("nav entry", ev("[...document.querySelectorAll('#nav a')].some(a=>a.textContent.includes('Конструктор'))"), True)
    fill("#b-dir", work)
    fill("#b-name", name)
    wait("document.querySelector('#b-show') && !document.querySelector('#b-show').disabled")
    h = ev("location.hash")
    check("url keeps the state", ("t=dir" in h, "n=" + name in h, "d=" in h), (True, True, True))
    ev("document.querySelector('#b-show').click()")
    wait("!!document.querySelector('#b-cmd')")
    cmd = ev("(document.querySelector('#b-cmd')||{}).textContent")
    check("dry command", cmd.split("\n(")[0], "Будет выполнено (без оболочки):\naia tab open %s --session agents --cwd %s --new" % (name, work))
    check("no confirm pressed, no result", ev("!!document.querySelector('#b-res')"), False)
    check("confirm button after dry", ev("!!document.querySelector('#b-go')"), True)
    fill("#b-dir", work + "/nope")
    check("edit drops the shown command and confirm", wait("!document.querySelector('#b-cmd') && !document.querySelector('#b-go')"), True)
    ev("document.querySelector('#b-show').click()")
    wait("!!document.querySelector('#b-res')")
    check("missing dir refused", "папки нет" in (ev("(document.querySelector('#b-res')||{}).textContent") or ""), True)
    c("Page.navigate", url="http://localhost:%d/#/builder?t=dir&n=%s&d=%s" % (PORT, name, work))
    ev("location.reload()")
    wait("!!document.querySelector('#b-name')")
    check("reload restores the form", (ev("document.querySelector('#b-name').value"), ev("document.querySelector('#b-dir').value")), (name, work))
finally:
    ch.terminate()
    srv.terminate()
    for d in (home, work, prof):
        shutil.rmtree(d, ignore_errors=True)
raise SystemExit(0 if ok else 1)
