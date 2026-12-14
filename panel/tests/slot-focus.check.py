# Проба вживую: клик по терминалу слота 2 переводит ввод в него (а не оставляет в слоте 1). Run: python3 agents-web/tests/slot-focus.check.py
import json, subprocess, time, urllib.request
from websockets.sync.client import connect
ws_ = [subprocess.check_output(['tmux', 'new-window', '-d', '-P', '-F', '#{window_id}', '-t', 'agents', '-n', n, 'cat -v']).decode().strip() for n in ('ztest1', 'ztest2')]
ch = subprocess.Popen(['google-chrome', '--headless=new', '--no-sandbox', '--no-proxy-server', '--remote-debugging-port=9334', '--user-data-dir=/tmp/kt/prof2', '--window-size=1400,700', 'about:blank'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(3)
tabs = json.load(urllib.request.urlopen('http://127.0.0.1:9334/json'))
ws = connect([t for t in tabs if t['type'] == 'page'][0]['webSocketDebuggerUrl'])
i = 0
def c(m, **p):
    global i; i += 1; ws.send(json.dumps({'id': i, 'method': m, 'params': p}))
    while True:
        r = json.loads(ws.recv())
        if r.get('id') == i: return r
def ev(x): return c('Runtime.evaluate', expression=x, returnByValue=True)['result']['result'].get('value')
def cap(w): return subprocess.check_output(['tmux', 'capture-pane', '-p', '-t', w]).decode().strip()
try:
    c('Page.navigate', url='http://agents.localhost/#/sessions?s=2h&o=ztest1,ztest2'); time.sleep(7)
    print('панелей', ev("document.querySelectorAll('.panel').length"), 'активная', ev("[...document.querySelectorAll('.panel')].findIndex(p=>p.classList.contains('active'))"))
    r = ev("(()=>{const f=document.querySelectorAll('iframe.term')[1].getBoundingClientRect();return [f.x+f.width/2,f.y+f.height/2]})()")
    for t in ('mouseMoved', 'mousePressed', 'mouseReleased'):
        c('Input.dispatchMouseEvent', type=t, x=r[0], y=r[1], button='left', clickCount=1); time.sleep(.3)
    time.sleep(.5)
    print('после клика: активная', ev("[...document.querySelectorAll('.panel')].findIndex(p=>p.classList.contains('active'))"),
          'activeElement iframe#', ev("[...document.querySelectorAll('iframe.term')].indexOf(document.activeElement)"))
    c('Input.insertText', text='QWE'); time.sleep(.7)
    print('слот1 получил', 'QWE' in cap(ws_[0]), '| слот2 получил', 'QWE' in cap(ws_[1]))
finally:
    ch.terminate()
    for w in ws_: subprocess.call(['tmux', 'kill-window', '-t', w])
