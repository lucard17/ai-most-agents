# Live check of the card's «Конфигурация» tab: opens the card of a stopped agent in headless Chrome against a private panel server
# (empty HOME, own port, fake tmux/claude/aimost, private tmux socket dir), switches to the tab, edits a field, saves, opens the
# restart modal and closes it. Asserts the address (&ct=cfg), the request bodies and the journal. «Перезапустить» / «Поднять» is NEVER pressed.
# Run: python3 panel/tests/config.check.py     (needs google-chrome and the `websockets` package)
import json, os, shutil, stat, subprocess, sys, tempfile, time, urllib.request
from websockets.sync.client import connect

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
SERVER = os.path.join(HERE, "..", "server.py")
PORT, DEBUG = 8795, 9339
home = tempfile.mkdtemp()
work = tempfile.mkdtemp()
prof = tempfile.mkdtemp()
fake = tempfile.mkdtemp()
SID = "11111111-2222-4333-8444-555555555555"
NAME = "chk-agent"
for n, body in (("tmux", "#!/bin/sh\nexit 0\n"), ("claude", "#!/bin/sh\necho '[]'\n"), ("aimost", "#!/bin/sh\necho chat\n"),
                ("claude-bot-a", '#!/bin/sh\nexec claude-capped "$@"\n')):             # the last one is an identity wrapper: a name with the protected prefix
    p = os.path.join(fake, n)
    with open(p, "w") as f:
        f.write(body)
    os.chmod(p, 0o755)
env = dict(os.environ, HOME=home, PATH=fake + os.pathsep + os.environ["PATH"], AIA_AIMOST=os.path.join(fake, "aimost"), TMUX_TMPDIR=fake,
           PYTHONPATH=os.path.join(REPO, "src") + os.pathsep + os.path.join(HERE, ".."))
env.pop("AIA_CONFIG_HOME", None)
os.makedirs(os.path.join(home, ".config", "ai-most-agents"))
with open(os.path.join(home, ".config", "ai-most-agents", "config.json"), "w") as f:
    json.dump({"protected_launcher_prefixes": ["claude-bot-"]}, f)
seed = ("from aia import recipe; import store; from collectors import registry\n"
        "recipe._write({'name': %r, 'session_id': %r, 'cwd': %r, 'agent': None, 'kind': 'interactive', 'args': [], 'user_set': []})\n"
        "db = store.connect(); registry.init(db); registry.touch(db, [%r]); db.close()\n") % (NAME, SID, work, NAME)
subprocess.run([sys.executable, "-c", seed], env=env, check=True)
srv = subprocess.Popen([sys.executable, SERVER, str(PORT)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
ch = subprocess.Popen(["google-chrome", "--headless=new", "--no-sandbox", "--no-proxy-server", "--remote-debugging-port=%d" % DEBUG, "--user-data-dir=" + prof, "about:blank"],
                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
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

    def fill(sel, val):
        ev("(()=>{const e=document.querySelector(%s);const s=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set;s.call(e,%s);e.dispatchEvent(new Event('input',{bubbles:true}))})()" % (json.dumps(sel), json.dumps(val)))

    def wait(expr, t=10):
        end = time.time() + t
        while time.time() < end:
            if ev(expr):
                return True
            time.sleep(0.2)
        return False

    url = "http://localhost:%d/#/sessions?s=1&a=%s" % (PORT, NAME)
    c("Page.navigate", url=url)
    check("card with the switch", wait("!!document.querySelector('#ct-cfg')"), True)
    check("overview is the default", ev("location.hash.includes('ct=')"), False)
    ev("window.__bodies=[];const f=window.fetch;window.fetch=(u,o)=>{if(o&&o.body)window.__bodies.push([String(u),o.body]);return f(u,o)}")
    ev("document.querySelector('#ct-cfg').click()")
    check("address keeps the tab", wait("location.hash.includes('ct=cfg')"), True)
    check("form is drawn from the engine", wait("!!document.querySelector('#cfg-ping\\\\.pct')"), True)
    check("the session parameters sit in the configuration tab, folded", wait("(()=>{const d=document.querySelector('#cfg')?.closest('div')?.parentElement?.querySelector('details.params')||document.querySelector('details.params');return !!d&&!d.open})()"), True)
    check("the header keeps the action buttons as icons", ev("(()=>{const h=document.querySelector('.slotcard .dhead');const s=h&&h.querySelector('#cfg-save'),r=h&&h.querySelector('#cfg-restart'),c=h&&h.querySelector('#ctl-copy');return !!s&&!!r&&!!c&&s.textContent.trim().length<4&&r.textContent.trim()==='▶'})()"), True)
    check("save is off without changes", ev("document.querySelector('#cfg-save').disabled"), True)
    check("start is on for a stopped session, in the sticky head", ev("(()=>{const b=document.querySelector('.slotcard .dhead #cfg-restart');return !!b && !b.disabled && b.title.startsWith('Запустить')})()"), True)
    check("no close button for a stopped session", ev("!document.querySelector('#hdr-close')"), True)
    fill("#cfg-ping\\.pct", "999")
    check("client range error", wait("!!document.querySelector('#e-ping\\\\.pct')"), True)
    check("save is off on a bad value", ev("document.querySelector('#cfg-save').disabled"), True)
    fill("#cfg-ping\\.pct", "60")
    check("dirty mark", wait("!!document.querySelector('#cfg-dirty')"), True)
    ev("document.querySelector('#ct-ov').click()")
    check("overview again, address drops ct", wait("!location.hash.includes('ct=')"), True)
    check("dirty mark stays on the switch", ev("!!document.querySelector('#ct-cfg .tag')"), True)
    ev("document.querySelector('#ct-cfg').click()")
    wait("location.hash.includes('ct=cfg')")
    check("the draft survived the switch", ev("document.querySelector('#cfg-ping\\\\.pct').value"), "60")
    c("Page.navigate", url=url + "&ct=cfg")
    ev("location.reload()")
    check("reload keeps the tab", wait("!!document.querySelector('#cfg-ping\\\\.pct')"), True)
    fill("#cfg-ping\\.pct", "60")
    wait("!document.querySelector('#cfg-save').disabled")
    ev("window.__bodies=[];const f=window.fetch;window.fetch=(u,o)=>{if(o&&o.body)window.__bodies.push([String(u),o.body]);return f(u,o)}")
    ev("document.querySelector('#cfg-save').click()")
    check("saved note", wait("(document.querySelector('#cfg-note')||{}).textContent?.startsWith('Сохранено')"), True)
    bodies = json.loads(ev("JSON.stringify(window.__bodies)"))
    check("save request: only the changed key, not dry", json.loads(bodies[0][1]), {"action": "config", "name": NAME, "changes": {"ping.pct": "60"}, "dry": False})
    check("form reloaded with own value", wait("document.querySelector('#d-ping\\\\.pct')!==null"), True)
    check("start stays on for a stopped session (no pending key needed)", ev("!document.querySelector('#cfg-restart').disabled"), True)
    fill("#cfg-cwd", work)                   # same directory: no change
    check("same value is no change", ev("!!document.querySelector('#cfg-dirty')"), False)
    sub = os.path.join(work, "sub")
    os.makedirs(sub)
    fill("#cfg-cwd", sub)
    wait("!document.querySelector('#cfg-save').disabled")
    ev("document.querySelector('#cfg-save').click()")
    wait("(document.querySelector('#cfg-note')||{}).textContent?.includes('перезапуска')")
    check("launch-time key enables the restart", wait("!document.querySelector('#cfg-restart').disabled"), True)
    ev("window.__bodies=[]")
    ev("document.querySelector('#cfg-restart').click()")
    check("modal opens with the dry command (new directory included)", wait("!!document.querySelector('#m-cmd') && document.querySelector('#m-cmd').textContent.includes('tab open %s --cwd %s')" % (NAME, sub)), True)
    check("modal lives in the session's info window, not in the body", ev("(()=>{const h=document.querySelector('#modal').parentElement,c=h.parentElement;return h.classList.contains('scoped')&&(c.classList.contains('drawerwrap')||c.classList.contains('slotcard'))})()"), True)
    check("the modal does not cover the whole window", ev("(()=>{const r=document.querySelector('#modal').getBoundingClientRect();return r.width<innerWidth-100})()"), True)
    check("focus moved into the dialog", ev("document.activeElement.id"), "modal-dialog")
    ev("document.querySelector('#modal-dialog').dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}))")
    check("Enter does not reopen or duplicate the modal", ev("document.querySelectorAll('#modal').length"), 1)
    check("modal topmost at its centre (nothing paints over it)", ev("(()=>{const r=document.querySelector('#modal').getBoundingClientRect();const e=document.elementFromPoint(r.left+r.width/2,r.top+r.height/2);return !!e.closest('#modal')})()"), True)
    check("modal names the session", ev("document.querySelector('#modal .nm').textContent"), NAME)
    check("modal covers exactly its session's info window", ev("(()=>{const m=document.querySelector('#modal').getBoundingClientRect(),c=document.querySelector('#modal').parentElement.parentElement.getBoundingClientRect();return Math.abs(m.width-c.width)<2&&Math.abs(m.height-c.height)<2})()"), True)
    check("modal lists the launch-time field", ev("document.querySelector('#modal .m-list').textContent.includes('Каталог')"), True)
    bodies = json.loads(ev("JSON.stringify(window.__bodies)"))
    check("the modal asks the dry command", [json.loads(b[1]) for b in bodies], [{"action": "up", "name": NAME, "dry": True}])
    ev("document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}));window.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape'}))")
    check("Esc closes the modal", wait("!document.querySelector('#modal')"), True)
    ev("document.querySelector('#cfg-restart').focus();document.querySelector('#cfg-restart').click()")
    wait("!!document.querySelector('#m-cancel')")
    ev("document.querySelector('#m-cancel').click()")
    check("Cancel closes the modal", wait("!document.querySelector('#modal')"), True)
    check("the node is removed", ev("document.querySelectorAll('.cmodal-host').length"), 0)
    check("focus returns to the opener", ev("document.activeElement.id"), "cfg-restart")
    ev("window.__real=window.fetch;window.fetch=(u,o)=>o&&o.body&&o.body.includes('\"dry\":false')?Promise.resolve(new Response(JSON.stringify({job:'j1'}),{status:200})):String(u).includes('/api/job')?Promise.resolve(new Response(JSON.stringify({done:false}),{status:200})):window.__real(u,o)")
    ev("document.querySelector('#cfg-restart').click()")
    wait("!!document.querySelector('#m-go')")
    ev("document.querySelector('#m-go').click()")
    check("a running restart can be hidden", wait("(document.querySelector('#m-cancel')||{}).textContent?.includes('Скрыть') && !document.querySelector('#m-cancel').disabled"), True)
    ev("document.querySelector('#m-cancel').click()")
    check("the modal is gone while the job runs", wait("!document.querySelector('#modal')"), True)
    check("the job bar shows it and the page stays usable", wait("(document.querySelector('#jobs')||{}).textContent?.includes('выполняется')"), True)
    ev("window.fetch=window.__real")
    check("model is a dropdown", ev("document.querySelector('#cfg-model').tagName"), "SELECT")
    ev("(()=>{const e=document.querySelector('#cfg-model');e.value='\\u0000other';e.dispatchEvent(new Event('change',{bubbles:true}))})()")
    check("«другая модель…» opens a text field", wait("!!document.querySelector('#cfg-model-other')"), True)
    fill("#cfg-model-other", "bad model")
    check("model rule on the client", wait("!!document.querySelector('#e-model')"), True)
    fill("#cfg-model-other", "my-own/model:1")
    check("a model outside the list is accepted", wait("!document.querySelector('#e-model') && !document.querySelector('#cfg-save').disabled"), True)
    ev("window.__real=window.fetch;window.fetch=(u,o)=>o&&o.body&&o.body.includes('\"config\"')?Promise.resolve(new Response(JSON.stringify({rc:1,result:{applied:{},restart:[],now:[],written:['ping.pct'],errors:{cwd:'no directory'}}}),{status:200})):window.__real(u,o)")
    ev("document.querySelector('#cfg-save').click()")
    check("written keys shown above the errors", wait("(document.querySelector('#cfg-written')||{}).textContent?.includes('записано')"), True)
    check("the error stays under its field", wait("!!document.querySelector('#e-cwd')"), True)
    ev("window.fetch=window.__real")
    ev("document.querySelector('#d-ping\\.pct')&&0")
    c("Page.navigate", url=url + "&ct=cfg")                              # a fresh form: the drafts above are dropped
    ev("location.reload()")
    wait("!!document.querySelector('#cfg-identity')")
    # identity: a select of the discovered wrappers, «нет» first; saved by the same form; the tag and the copy dialog on the overview
    check("identity is a select with «нет» and the wrapper", ev("(()=>{const e=document.querySelector('#cfg-identity');return e.tagName+':'+[...e.options].map(o=>o.value).join(',')})()"), "SELECT:,claude-bot-a")
    ev("(()=>{const e=document.querySelector('#cfg-identity');e.value='claude-bot-a';e.dispatchEvent(new Event('change',{bubbles:true}))})()")
    ev("window.__bodies=[];const f=window.fetch;window.fetch=(u,o)=>{if(o&&o.body)window.__bodies.push([String(u),o.body]);return f(u,o)}")
    ev("document.querySelector('#cfg-save').click()")
    check("identity saved by the form", wait("(document.querySelector('#cfg-note')||{}).textContent?.startsWith('Сохранено')"), True)
    saved = [json.loads(b[1]) for b in json.loads(ev("JSON.stringify(window.__bodies)")) if '"config"' in b[1]]
    check("save request carries the identity name", saved[0]["changes"], {"identity": "claude-bot-a"})
    check("identity is shown as the recipe's own, with a «снять» button", wait("!!document.querySelector('#d-identity')"), True)
    ev("document.querySelector('#d-identity').click()")
    check("«снять» disarms nothing yet: the draft says it will be cleared", wait("(document.querySelector('#f-identity .dim')||{}).textContent?.includes('снята')"), True)
    ev("document.querySelector('#d-identity').click()")                  # cancel the clearing: the wrapper stays
    # the wrapper contract: the fake wrapper ends with a hard exec, so the note and the fix dialog are offered; «Починить» edits the temp file only
    wrapper = os.path.join(fake, "claude-bot-a")
    hard = open(wrapper).read()
    check("the contract note appears for a wrapper that does not run AIA_INNER", wait("(document.querySelector('#idfix-note')||{}).textContent?.includes('Обёртка не исполняет AIA_INNER: смена провайдера не подействует')"), True)
    ev("document.querySelector('#idfix-open').click()")
    check("the fix dialog shows the diff", wait("(document.querySelector('#fx-diff')||{}).textContent?.includes('AIA_INNER')"), True)
    check("the fix dialog lives in the session's own tab", ev("document.querySelector('#modal').parentElement.classList.contains('scoped')"), True)
    check("nothing is written by the diff", open(wrapper).read(), hard)
    ev("document.querySelector('#fx-go').click()")
    check("«Применить» reports", wait("(document.querySelector('#fx-res')||{}).textContent?.startsWith('Готово')"), True)
    check("the wrapper now runs AIA_INNER and a backup lies beside it", ("AIA_INNER" in open(wrapper).read(), len([n for n in os.listdir(fake) if n.startswith("claude-bot-a.aia-bak-")])), (True, 1))
    check("the note is gone after the fix", wait("!document.querySelector('#idfix-note')"), True)
    ev("document.querySelector('#fx-undo').click()")
    check("«Откатить» reports", wait("(document.querySelector('#fx-res')||{}).textContent?.startsWith('Откачено')"), True)
    check("the wrapper is as it was", open(wrapper).read(), hard)
    check("the note is back after the undo", wait("!!document.querySelector('#idfix-note')"), True)
    ev("document.querySelector('#fx-cancel').click()")
    check("the fix dialog closes and leaves no node", wait("!document.querySelector('#modal') && document.querySelectorAll('.cmodal-host').length===0"), True)
    ev("document.querySelector('#ct-ov').click()")
    check("the card header shows the identity as a tag", wait("(document.querySelector('#ct-identity')||{}).textContent==='claude-bot-a'", 15), True)
    ev("document.querySelector('#ctl-copy').click()")
    check("«Копия…» opens the shared dialog in the session's own tab", wait("!!document.querySelector('#cp-name') && document.querySelector('#modal').parentElement.classList.contains('scoped')"), True)
    check("«Показать» is off without a name", ev("document.querySelector('#cp-show').disabled"), True)
    fill("#cp-name", "Bad Name")
    check("a bad name is told at once", wait("!!document.querySelector('#cp-problem')"), True)
    fill("#cp-name", "chk-copy")
    wait("!document.querySelector('#cp-problem') && !document.querySelector('#cp-show').disabled")
    ev("document.querySelector('#cp-show').click()")
    check("the dry step says what is copied (identity included), nothing yet", wait("(document.querySelector('#cp-shown')||{}).textContent?.includes('identity')"), True)
    check("no recipe is made by the dry step", os.path.exists(os.path.join(home, ".local", "state", "ai-most-agents", "recipes", "chk-copy.json")), False)
    ev("document.querySelector('#cp-go').click()")
    check("the copy is made", wait("(document.querySelector('#cp-res')||{}).textContent?.startsWith('Готово')"), True)
    check("«Поднять» is offered and NOT pressed", ev("!!document.querySelector('#cp-up') && !document.querySelector('#cp-up-res')"), True)
    check("the new recipe has the identity and no conversation",
          json.load(open(os.path.join(home, ".local", "state", "ai-most-agents", "recipes", "chk-copy.json"))).get("identity", "") + "|" +
          str("session_id" in json.load(open(os.path.join(home, ".local", "state", "ai-most-agents", "recipes", "chk-copy.json")))), "claude-bot-a|False")
    ev("document.querySelector('#cp-cancel').click()")
    check("the dialog closes and leaves no node", wait("!document.querySelector('#modal') && document.querySelectorAll('.cmodal-host').length===0"), True)
    c("Page.navigate", url="http://localhost:%d/#/sessions?s=1&m=attention" % PORT)
    check("the attention window is the shared modal", wait("!!document.querySelector('.cmodal-bg > .cmodal.wide')"), True)
    check("attention dialog keeps its width", ev("Math.round(document.querySelector('.cmodal.wide').getBoundingClientRect().width)>=Math.min(760,innerWidth*.92)-2"), True)
    check("attention has its close button", ev("!!document.querySelector('#attn-close')"), True)
    ev("document.querySelector('#attn-close').click()")
    check("the close button closes it and leaves no node", wait("!document.querySelector('#modal') && document.querySelectorAll('.cmodal-host').length===0"), True)
    slot_url = "http://localhost:%d/#/sessions?s=1&o=%s&a=%s" % (PORT, NAME, NAME)        # the agent in a slot: the info window belongs to its tab
    c("Page.navigate", url=slot_url)
    ev("location.reload()")
    check("slot layout: the info window is the slot's own", wait("!!document.querySelector('.panel .slotcard #cfg, .panel .slotcard .drawer')"), True)
    check("the head of the info window is sticky", ev("getComputedStyle(document.querySelector('.slotcard .dhead')).position"), "sticky")
    check("an address with &a= puts the agent into a slot (no side card)", ev("document.querySelectorAll('.drawerwrap').length"), 0)
    check("the overview has no session parameters block (it is in the configuration)", ev("document.querySelectorAll('.slotcard details.params').length"), 0)
    check("slot layout: a link's card is the tab's own — the slot's ⓘ switch stays off", ev("document.querySelectorAll('.ph .k.info.on').length"), 0)
    check("the tab card is in the address as f=, not the slot's mode i=", ev("location.hash.includes('f=chk-agent') && !location.hash.includes('i=')"), True)
    ev("document.querySelector('.ph .tab').dispatchEvent(new MouseEvent('contextmenu',{bubbles:true,clientX:40,clientY:40}))")
    check("the tab menu offers to hide the tab's info window", wait("[...document.querySelectorAll('.tabmenu div')].some(d=>d.textContent.includes('Скрыть информацию'))"), True)
    ev("[...document.querySelectorAll('.tabmenu div')].find(d=>d.textContent.includes('Скрыть информацию')).click()")
    check("hiding closes the info window", wait("!document.querySelector('.slotcard')"), True)
    ev("document.querySelector('.ph .tab').dispatchEvent(new MouseEvent('contextmenu',{bubbles:true,clientX:40,clientY:40}))")
    ev("[...document.querySelectorAll('.tabmenu div')].find(d=>d.textContent.includes('Информация')).click()")
    check("the tab menu opens it again", wait("!!document.querySelector('.slotcard')"), True)
    check("a tab's ⓘ does not turn the slot's switch on", ev("document.querySelectorAll('.ph .k.info.on').length"), 0)
    time.sleep(0.6)                                                   # the key listener is an effect: it is attached a moment after the window is drawn
    ev("window.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape'}))")
    check("one Esc leaves the info window open", ev("!!document.querySelector('.slotcard')"), True)
    ev("window.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape'}));window.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape'}))")      # the pair
    check("Esc Esc closes the info window", wait("!document.querySelector('.slotcard')"), True)
    c("Page.navigate", url="http://localhost:%d/#/sessions?s=1&o=%s*%%2Bchk-copy&i=0" % (PORT, NAME))     # two tabs, the slot's info mode on
    ev("location.reload()")
    check("info mode: the slot shows the info of its current tab", wait("!!document.querySelector('.panel .slotcard')"), True)
    ev("document.querySelectorAll('.ph .tab')[1].click()")
    time.sleep(1.2)                                                   # long enough for any effect to pull the slot back to the first tab
    check("info mode: the other tab is shown, not the first one again", ev("document.querySelector('.ph .tab.on').textContent.includes('chk-copy')"), True)
    check("info mode: the other tab shows its own info", ev("!!document.querySelector('.panel .slotcard')"), True)
    check("info mode stays in the address", ev("location.hash.includes('i=0')"), True)
    ev("document.querySelector('.ph .k.info').click()")
    check("the switch turns the mode off", wait("!document.querySelector('.slotcard')"), True)
    ev("document.querySelectorAll('.ph .tab')[0].click()")
    check("with the mode off a tab shows no info window", ev("!document.querySelector('.slotcard') && document.querySelector('.ph .tab.on').textContent.includes('chk-agent')"), True)
    ev("document.querySelectorAll('.ph .tab')[0].dispatchEvent(new MouseEvent('contextmenu',{bubbles:true,clientX:40,clientY:40}))")
    wait("[...document.querySelectorAll('.tabmenu div')].some(d=>d.textContent.includes('Информация'))")
    ev("[...document.querySelectorAll('.tabmenu div')].find(d=>d.textContent.includes('Информация')).click()")
    check("a tab's own info shows for that tab only, not the slot's mode", wait("!!document.querySelector('.slotcard')") and ev("document.querySelectorAll('.ph .k.info.on').length===0"), True)
    ev("document.querySelectorAll('.ph .tab')[1].click()")
    check("the other tab stays a terminal (per-tab card, not the slot mode)", ev("!document.querySelector('.slotcard')"), True)
    log = json.load(urllib.request.urlopen("http://localhost:%d/api/actions" % PORT))["actions"]
    check("journal: key names only, nothing about up", sorted((r["kind"], r["detail"]) for r in log), [("config", "keys=cwd"), ("config", "keys=identity"), ("config", "keys=ping.pct"), ("copy", "to=chk-copy"),
                                                                  ("identity-fix", "identity=claude-bot-a"), ("identity-undo", "identity=claude-bot-a")])
finally:
    ch.terminate()
    srv.terminate()
    for pr in (ch, srv):
        try: pr.wait(10)
        except Exception: pr.kill()
    time.sleep(1)                      # chrome's helper processes finish writing the profile
    for d in (home, work, prof, fake):
        shutil.rmtree(d, ignore_errors=True)
raise SystemExit(0 if ok else 1)
