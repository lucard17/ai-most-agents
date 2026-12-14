# Проба вживую (не unittest): Ctrl+Enter/Shift+Enter из браузерного терминала доходят до tmux-окна как отдельные клавиши.
# Run: python3 agents-web/tests/term-keys.check.py  (нужны agents-web, ttyd-agents, tmux-agents, google-chrome, python websockets). Ждём ^[[27;5;13~ и ^[[27;2;13~.
import json,subprocess,time,urllib.request,sys
from websockets.sync.client import connect
W=subprocess.check_output(['tmux','new-window','-d','-P','-F','#{window_id}','-t','agents','-n','ztest',"printf '\\033[>4;2m'; cat -v"]).decode().strip()
ch=subprocess.Popen(['google-chrome','--headless=new','--no-sandbox','--no-proxy-server','--remote-debugging-port=9333','--user-data-dir=/tmp/kt/prof','--window-size=1200,800','about:blank'],stderr=subprocess.DEVNULL)
time.sleep(3)
tabs=json.load(urllib.request.urlopen('http://127.0.0.1:9333/json'))
ws=connect([t for t in tabs if t['type']=='page'][0]['webSocketDebuggerUrl'])
i=0
def c(m,**p):
    global i; i+=1; ws.send(json.dumps({'id':i,'method':m,'params':p}))
    while True:
        r=json.loads(ws.recv())
        if r.get('id')==i: return r
try:
    c('Page.navigate',url='http://agents.localhost/#/sessions?s=1&o=ztest'); time.sleep(6)
    c('Runtime.evaluate',expression="(()=>{const f=document.querySelector('iframe.term');f.contentDocument.querySelector('textarea').focus();return 1})()")
    def key(mod,txt=None):
        for t in ('rawKeyDown','keyUp'):
            c('Input.dispatchKeyEvent',type=t,modifiers=mod,key='Enter',code='Enter',windowsVirtualKeyCode=13,nativeVirtualKeyCode=13,text='\r' if t=='rawKeyDown' else '')
    c('Input.insertText',text='ab'); time.sleep(.5); print('typed',repr(subprocess.check_output(['tmux','capture-pane','-p','-t',W]).decode().strip()))
    print(c('Runtime.evaluate',expression="String(!!document.querySelector('iframe.term').contentWindow.term)+' '+document.querySelectorAll('iframe').length")['result'])
    for name,mod in (('plain',0),('ctrl',2),('shift',8)):
        c('Runtime.evaluate',expression="0"); key(mod); time.sleep(0.7)
        print(name, repr(subprocess.check_output(['tmux','capture-pane','-p','-t',W]).decode().strip()[-60:]))
finally:
    ch.terminate(); subprocess.call(['tmux','kill-window','-t',W])
