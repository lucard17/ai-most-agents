# Проба вживую (не unittest): ссылка-путь в терминале слота открывает файл оверлеем поверх сессии, Esc/«Назад» возвращает
# к тому же терминалу (iframe не пересоздан, фокус/прокрутка/ввод живы); markdown с таблицей и Mermaid; относительная
# ссылка; исходник и переход к строке. Run: python3 panel/tests/file-viewer.check.py (нужны agents-web, ttyd-agents, tmux,
# google-chrome, python websockets). Создаёт временные файлы в ~ и окно tmux ztest-fv, убирает за собой.
import json, os, shutil, subprocess, tempfile, time, urllib.request
from websockets.sync.client import connect

HOME = os.path.expanduser("~")
HERE = os.path.dirname(os.path.realpath(__file__))
AIA = os.path.join(HERE, "..", "..", "bin", "aia")
tmp = tempfile.mkdtemp(prefix="fv-check-", dir=HOME)
os.makedirs(os.path.join(tmp, "sub"))
doc = os.path.join(tmp, "doc.md")
child = os.path.join(tmp, "sub", "child.md")
src = os.path.join(tmp, "src.py")
open(doc, "w", encoding="utf-8").write(
    "# Проверка файла\n\n| A | B |\n|---|---|\n| 1 | 2 |\n\n"
    "Относительная ссылка: [ребёнок](sub/child.md) и [код](src.py#L12).\n\n"
    "```mermaid\ngraph LR\n  A[старт] --> B[финиш]\n```\n")
open(child, "w", encoding="utf-8").write("# Ребёнок\n\nтекст ребёнка\n")
open(src, "w", encoding="utf-8").write("".join("line %d\n" % i for i in range(1, 41)))
print("fixtures:", tmp)

wid = subprocess.check_output(["tmux", "new-window", "-d", "-P", "-F", "#{window_id}", "-t", "agents", "-n", "ztest-fv", "cat"]).decode().strip()
pid = subprocess.check_output(["tmux", "display-message", "-p", "-t", wid, "#{pane_pid}"]).decode().strip()
sessfile = os.path.join(HOME, ".claude", "sessions", "ztest-fv.json")
open(sessfile, "w").write(json.dumps({"name": "ztest-fv", "pid": int(pid), "status": "idle", "statusUpdatedAt": int(time.time() * 1000), "cwd": tmp}))
ch = subprocess.Popen(["google-chrome", "--headless=new", "--no-sandbox", "--no-proxy-server", "--remote-debugging-port=9335",
                       "--user-data-dir=/tmp/kt/fvprof", "--window-size=1500,900", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(3)
tabs = json.load(urllib.request.urlopen("http://127.0.0.1:9335/json"))
ws = connect([t for t in tabs if t["type"] == "page"][0]["webSocketDebuggerUrl"])
i = 0
def c(m, **p):
    global i; i += 1; ws.send(json.dumps({"id": i, "method": m, "params": p}))
    while True:
        r = json.loads(ws.recv())
        if r.get("id") == i: return r
def ev(x):
    r = c("Runtime.evaluate", expression=x, returnByValue=True, awaitPromise=True)
    if "exceptionDetails" in r.get("result", {}): print("JS EXC", r["result"]["exceptionDetails"].get("text"), x[:120])
    return r.get("result", {}).get("result", {}).get("value")
def wait(js, t=8):
    end = time.time() + t
    while time.time() < end:
        v = ev(js)
        if v: return v
        time.sleep(0.2)
    return ev(js)
def mouse(t, x, y):
    c("Input.dispatchMouseEvent", type=t, x=x, y=y, button="left", clickCount=1); time.sleep(0.12)
def wheel(x, y, n=1):
    for _ in range(n):
        c("Input.dispatchMouseEvent", type="mouseWheel", x=x, y=y, deltaX=0, deltaY=-120); time.sleep(0.25)
    time.sleep(0.6)
def esc():
    for t in ("rawKeyDown", "keyUp"):
        c("Input.dispatchKeyEvent", type=t, key="Escape", code="Escape", windowsVirtualKeyCode=27, nativeVirtualKeyCode=27)
    time.sleep(0.4)
def send(line):
    subprocess.run(["tmux", "send-keys", "-t", wid, "-l", line], check=True)
    subprocess.run(["tmux", "send-keys", "-t", wid, "Enter"], check=True)
def tmux_state():
    return subprocess.check_output(["tmux", "display-message", "-p", "-t", wid, "#{pane_in_mode} #{scroll_position}"]).decode().strip()

# координаты ячейки строки буфера (найденный текст в видимой области) в координатах страницы
CELL = """(needle) => {
  const f = document.querySelector('iframe.term'); const t = f.contentWindow.term; const b = t.buffer.active;
  const r = f.getBoundingClientRect(); const s = f.contentDocument.querySelector('.xterm-screen').getBoundingClientRect();
  const cols = t.cols, rows = t.rows; const cw = s.width / cols, ch = s.height / rows;
  for (let y = b.viewportY; y < Math.min(b.length, b.viewportY + rows); y++) { const ln = b.getLine(y); if (!ln) continue; const txt = ln.translateToString(true);
    const x = txt.indexOf(needle); if (x >= 0) return { x: r.left + s.left + (x + 2) * cw, y: r.top + s.top + (y - b.viewportY + 0.5) * ch, has: true, y0: y };
  }
  return { has: false, len: b.length, vp: b.viewportY, dump: [0,1,2].map(y => b.getLine(b.viewportY + y) && b.getLine(b.viewportY + y).translateToString(true)) };
}"""
cell = lambda needle: ev("(" + CELL + ")(%s)" % json.dumps(needle))
def click_cell(needle, hover_check=False):
    p = cell(needle)
    if not p or not p.get("has"): raise SystemExit("не нашли в терминале видимым: " + needle + " -> " + repr(p))
    mouse("mouseMoved", p["x"] - 30, p["y"]); mouse("mouseMoved", p["x"], p["y"]); time.sleep(0.6)
    if hover_check:
        print("  hover: курсор-ссылка:", ev("!!document.querySelector('iframe.term').contentDocument.querySelector('.xterm-cursor-pointer')"))
    mouse("mousePressed", p["x"], p["y"]); mouse("mouseReleased", p["x"], p["y"]); time.sleep(0.8)
    return p
def overlay():
    return ev("document.querySelector('.doc-ov .p') ? document.querySelector('.doc-ov .p').textContent : ''")
def framed():
    return ev("document.querySelector('iframe.term') === window.__fvIframe && document.querySelector('iframe.term').contentWindow.term === window.__fvTerm")
def focus_ok():
    return ev("document.activeElement === document.querySelector('iframe.term') || document.querySelector('iframe.term').contentDocument.activeElement.tagName === 'TEXTAREA'")

try:
    c("Page.navigate", url="http://agents.localhost/#/sessions?s=1&o=ztest-fv"); time.sleep(8)
    print("1 терминал:", ev("!!document.querySelector('iframe.term') && !!document.querySelector('iframe.term').contentWindow.term"))
    print("  cwd в дереве:", ev("fetch('/api/tree').then(r=>r.json()).then(j=>{let o=[];for(const g of j.groups)for(const i of g.items)if(i.name==='ztest-fv')o.push(i.cwd);return o.join(',')})"))
    ev("window.__fvIframe = document.querySelector('iframe.term'); window.__fvTerm = document.querySelector('iframe.term').contentWindow.term")
    time.sleep(3)                                  # дать ttyd подключиться к tmux-виду
    # путь — не последней строкой: под ним 10 строк запаса (для прокрутки в copy-mode); вывод идёт уже в подключённый терминал
    for n in range(1, 71): send("строка %d" % n)
    send("файл %s и код %s:12 и sub/child.md" % (doc, src))
    for n in range(71, 81): send("строка %d" % n)
    time.sleep(0.8)
    # 2 ссылка в терминале → оверлей
    click_cell("/doc.md", hover_check=True)
    print("2 оверлей открыт:", ev("!!document.querySelector('.doc-ov')"), "| путь:", overlay())
    print("  markdown h1:", ev("document.querySelector('.doc-ov .md h1') && document.querySelector('.doc-ov .md h1').textContent"),
          "| таблица ячеек:", ev("document.querySelectorAll('.doc-ov .md table.md-tbl td').length"))
    print("  mermaid:", wait("document.querySelector('.doc-ov .md-mermaid-done svg') ? 'svg' : (document.querySelector('.doc-ov .md-mermaid-err') ? 'err' : '')", 10),
          "| ошибок:", ev("document.querySelectorAll('.doc-ov .md-mermaid-err').length"))
    print("  терминал под оверлеем не размонтирован:", framed())
    # 3 относительная ссылка в markdown → тот же оверлей
    ev("(() => { const a = [...document.querySelectorAll('.doc-ov .md a[data-doc]')].find(x => x.textContent === 'ребёнок'); a && a.click(); })()"); time.sleep(0.7)
    print("3 относительная ссылка:", overlay(), "| текст:", ev("document.querySelector('.doc-ov .md') && document.querySelector('.doc-ov .md').textContent.includes('текст ребёнка')"))
    # 4 Esc → назад к терминалу
    esc()
    print("4 Esc закрыл оверлей:", ev("!document.querySelector('.doc-ov')"), "| тот же iframe и терм:", framed(), "| фокус вернулся:", focus_ok())
    # 5 переход к строке: src.py:12 в терминале
    click_cell("/src.py:12")
    print("5 клик по src.py:12 →", overlay(), "| исходник:", ev("!!document.querySelector('.doc-ov .doc-src')"),
          "| строка:", ev("(()=>{const h=document.querySelector('.doc-ov .doc-src .ls.hl');return h?h.getAttribute('data-ln')+' '+h.querySelector('.ln-t').textContent:''})()"))
    esc()
    # 6 markdown: ссылка «код» с #L12 → исходник на строке 12; переключение исходник/просмотр; «← Назад»
    click_cell("/doc.md")
    print("  markdown снова открыт:", ev("!!document.querySelector('.doc-ov .md')"))
    ev("(() => { const a = [...document.querySelectorAll('.doc-ov .md a[data-doc]')].find(x => x.textContent === 'код'); a && a.click(); })()"); time.sleep(0.7)
    print("6 ссылка с #L12 →", overlay(), "| строка:", ev("(()=>{const h=document.querySelector('.doc-ov .doc-src .ls.hl');return h?h.getAttribute('data-ln')+' '+h.querySelector('.ln-t').textContent:''})()"))
    esc()
    click_cell("/doc.md")
    ev("(() => { const b = document.querySelector('.doc-ov-src'); b && b.click(); })()"); time.sleep(0.4)
    print("  «Исходник» → исходник:", ev("!!document.querySelector('.doc-ov .doc-src')"), "| кнопка:", ev("document.querySelector('.doc-ov-src') && document.querySelector('.doc-ov-src').textContent"))
    ev("(() => { const b = document.querySelector('.doc-ov-src'); b && b.click(); })()"); time.sleep(0.5)
    print("  «Просмотр» → markdown:", ev("!!document.querySelector('.doc-ov .md')"), "| кнопка:", ev("document.querySelector('.doc-ov-src') && document.querySelector('.doc-ov-src').textContent"))
    ev("(() => { const b = document.querySelector('.doc-ov-back'); b && b.click(); })()"); time.sleep(0.5)
    print("  «← Назад» закрыл оверлей:", ev("!document.querySelector('.doc-ov')"), "| тот же iframe и терм:", framed())
    # 7 прокрутка: колесо → tmux copy-mode, путь ещё виден (запас 10 строк) → клик по нему → оверлей; Esc — позиция та же
    pt = ev("(()=>{const r=document.querySelector('iframe.term').getBoundingClientRect();return [r.left+r.width/2,r.top+r.height/2]})()")
    wheel(pt[0], pt[1], 2)
    st0 = tmux_state(); pos0 = ev("document.querySelector('iframe.term').contentWindow.term.buffer.active.viewportY")
    print("7 прокрутка терминала (copy-mode):", st0, "| viewportY:", pos0)
    click_cell("/doc.md")
    print("  оверлей из прокрученного терминала:", overlay(), "| copy-mode на месте:", tmux_state())
    esc()
    print("  после Esc: тот же iframe и терм:", framed(), "| copy-mode та же:", tmux_state() == st0, tmux_state(), "| фокус:", focus_ok())
    subprocess.run(["tmux", "send-keys", "-t", wid, "q"], check=True); time.sleep(0.5)   # выйти из copy-mode
    # 8 ввод, набранный до открытия оверлея, пережил его: QWE + (оверлей+Esc) + ZZZ Enter → cat выводит QWEZZZ
    ev("document.querySelector('iframe.term').contentWindow.term.focus()")
    c("Input.insertText", text="QWE"); time.sleep(0.4)
    click_cell("/doc.md")
    print("8 оверлей поверх набранного ввода:", ev("!!document.querySelector('.doc-ov')"))
    esc()
    print("  фокус вернулся:", focus_ok())
    ev("document.querySelector('iframe.term').contentWindow.term.focus()")
    c("Input.insertText", text="ZZZ\r"); time.sleep(0.8)
    pane = subprocess.check_output(["tmux", "capture-pane", "-p", "-t", wid]).decode()
    print("  ввод пережил оверлей (QWEZZZ в выводе cat):", "QWEZZZ" in pane)
    # 9 «назад» браузера закрывает оверлей (открытие — запись в историю); F5 восстанавливает оверлей из адреса
    click_cell("/doc.md")
    h1 = ev("location.hash")
    ev("history.back()"); time.sleep(0.8)
    print("9 браузерное «назад»:", "оверлей закрыт:", ev("!document.querySelector('.doc-ov')"), "| тот же iframe и терм:", framed())
    click_cell("/doc.md")
    c("Page.reload"); time.sleep(9)
    print("  F5: ov в адресе:", "ov=" in h1, "| оверлей восстановлен:", ev("!!document.querySelector('.doc-ov')"), "| путь:", overlay())
finally:
    ch.terminate()
    subprocess.call(["tmux", "kill-window", "-t", wid])
    try: os.remove(sessfile)
    except OSError: pass
    shutil.rmtree(tmp, ignore_errors=True)
    try: subprocess.call([AIA, "forget", "ztest-fv"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
    except Exception: pass
