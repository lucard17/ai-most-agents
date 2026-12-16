# Проба вживую: страница без параметров поднимает последнее состояние слотов из localStorage; явная схема без слотов — не трогается.
# Run: python3 panel/tests/last-state.check.py
import json, subprocess, time, urllib.request
from websockets.sync.client import connect
ch = subprocess.Popen(['google-chrome', '--headless=new', '--no-sandbox', '--no-proxy-server', '--remote-debugging-port=9335', '--user-data-dir=/tmp/kt/prof-last', 'about:blank'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(3)
tabs = json.load(urllib.request.urlopen('http://127.0.0.1:9335/json'))
ws = connect([t for t in tabs if t['type'] == 'page'][0]['webSocketDebuggerUrl'])
i = 0
def c(m, **p):
    global i; i += 1; ws.send(json.dumps({'id': i, 'method': m, 'params': p}))
    while True:
        r = json.loads(ws.recv())
        if r.get('id') == i: return r
def ev(x): return c('Runtime.evaluate', expression=x, returnByValue=True)['result']['result'].get('value')
ok = True
def check(name, got, want):
    global ok
    good = got == want; ok &= good; print('ok  ' if good else 'FAIL', name, '' if good else f'got {got!r} want {want!r}')
try:
    c('Page.navigate', url='http://agents.localhost/#/sessions?s=2h&o=aaa,bbb'); time.sleep(2)
    check('state saved', json.loads(ev("localStorage.getItem('lastSessions')") or 'null'), {'s': '2h', 'o': 'aaa,bbb', 'c': ''})
    c('Page.navigate', url='http://agents.localhost/#/'); ev('location.reload()'); time.sleep(2)
    check('bare address restored', ev('location.hash'), '#/sessions?s=2h&o=aaa,bbb')
    c('Page.navigate', url='http://agents.localhost/#/sessions?s=1'); ev('location.reload()'); time.sleep(2)
    check('explicit empty scheme kept', ev('location.hash'), '#/sessions?s=1')
finally:
    ev("localStorage.removeItem('lastSessions')"); ch.terminate()
raise SystemExit(0 if ok else 1)
