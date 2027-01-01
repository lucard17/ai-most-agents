"""Static rules of the page's files that a browser-less test can keep: every modal dialog of the panel goes through the shared
`web/ui/modal.js` (no native confirm/prompt/alert, no hand-made overlays), the dialog is mounted outside the card, the model
fields are text inputs with a list."""
import json, os, re, unittest

WEB = os.path.join(os.path.dirname(__file__), "..", "web")


def read(rel):
    with open(os.path.join(WEB, rel), encoding="utf-8") as f:
        text = f.read()
    if rel == "views/sessions.js":                       # the page is split into views/sessions/*.js: its rules are kept across all of the parts
        d = os.path.join(WEB, "views", "sessions")
        for n in sorted(os.listdir(d)):
            with open(os.path.join(d, n), encoding="utf-8") as f:
                text += "\n" + f.read()
    return text


class Static(unittest.TestCase):
    def test_the_page_reacts_to_sse_events_and_keeps_polling_as_fallback(self):
        kit = read("ui/kit.js")
        self.assertIn("new EventSource('/api/events')", kit)
        self.assertIn("export function topicsFor(url)", kit)
        self.assertIn("if (p === '/api/attention') return ['tree', 'limits'];", kit)
        self.assertIn("if (p === '/api/limits') return ['limits'];", kit)
        self.assertIn("if (p === '/api/session-mode') return ['mode'];", kit)
        self.assertIn("p === '/api/provider-sessions'", kit)                 # live sessions by provider follow the tree topic
        self.assertIn("if (p === '/api/role' || p === '/api/deepseek' || p === '/api/models' || p.startsWith('/api/usage')) return ['usage', 'limits'];", kit)
        self.assertIn("export function watchTopics(topics, fn, onState)", kit)
        self.assertIn("export const bump = topics => evFire(topics || ['tree']);", kit)
        self.assertIn("EV.es.addEventListener('change'", kit)
        self.assertIn("slow ? Math.max(ms, 30000) : ms", kit)                 # SSE open → rare fallback, closed → the old cadence
        self.assertIn("if (r.ok) bump(POST_TOPICS(url));", kit)              # optimistic refresh after a POST
        self.assertIn("if (!x.rc) bump(['tree']);", read("ui/actions.js"))   # and when a long job is done
        js = read("views/sessions.js")
        self.assertIn("watchTopics(['limits'], go)", js)                     # the manual limits poll also hears events
        self.assertIn("watchTopics(['mode'], go)", js)                       # and the inbox mode switch
        with open(os.path.join(WEB, "..", "server.py"), encoding="utf-8") as f:
            srv = f.read()
        self.assertIn('"/api/events": lambda h, q: h._events()', srv)    # the route table
        self.assertIn('self.send_header("Content-Type", "text/event-stream; charset=utf-8")', srv)
        self.assertIn('self.send_header("X-Accel-Buffering", "no")', srv)
        self.assertIn("EVENTS.publish([", srv)

    def native_hits(self):
        hit = []
        for root, _, files in os.walk(os.path.join(WEB, "views")):
            for n in sorted(files):
                if n.endswith(".js"):
                    hit += self.native_in(os.path.relpath(os.path.join(root, n), WEB), os.path.join(root, n))
        for n in sorted(os.listdir(os.path.join(WEB, "ui"))):
            if n.endswith(".js"):
                hit += self.native_in("ui/" + n, os.path.join(WEB, "ui", n))
        return hit

    @staticmethod
    def native_in(rel, path):
        with open(path, encoding="utf-8") as f:
            return ["%s:%d" % (rel, i) for i, line in enumerate(f, 1) if re.search(r"(?<![\w.])(confirm|prompt|alert)\s*\(", line)]

    def test_no_native_dialog_and_no_hand_made_overlay_left_in_the_page(self):
        self.assertEqual(self.native_hits(), [], "native confirm/prompt/alert: " + ", ".join(self.native_hits()))
        css = read("style.css")
        for sel in re.findall(r"(?:^|\})\s*([^{}@]+)\{", css):          # the hand-made overlay classes are gone
            for part in (x.strip() for x in sel.split(",")):
                self.assertFalse(part.startswith(".modal"), part)
                self.assertFalse(part.startswith("#modal-bg"), part)
        self.assertIn(".cmodal-bg", css)                                   # the shared one stays

    def test_the_attention_window_is_the_shared_modal(self):
        js = read("views/attention.js")
        self.assertIn("import { Modal } from '/ui/modal.js';", js)
        self.assertIn('html`<${Modal} title="✋ Внимание"', js)
        self.assertIn('id="attn-close"', js)                                # the close button, as before
        self.assertNotIn("modal-bg", js)
        self.assertIn(".cmodal.wide{", read("style.css"))                   # and its own width

    def test_the_promises_of_the_page_use_the_shared_dialog_helpers(self):
        for rel in ("views/agent.js", "ui/actions.js", "views/sessions.js"):
            js = read(rel)
            for name in ("dialogConfirm", "dialogAlert", "dialogPrompt"):
                if name in js:
                    self.assertIn("from '/ui/dialog.js'", js, rel)
        kit = read("ui/dialog.js")
        for name in ("export function dialogConfirm", "export function dialogAlert", "export function dialogPrompt"):
            self.assertIn(name, kit)
        self.assertIn("import { Modal } from '/ui/modal.js';", kit)         # one Modal, one look and behaviour
        self.assertIn("onClose=${() => finish(null)}", kit)                 # Esc and the scrim = cancel
        self.assertIn("e.key === 'Enter'", kit)                             # Enter submits
        self.assertIn("data-default", kit)

    def test_dialog_uses_its_own_classes_and_mounts_in_the_body(self):
        js = read("ui/modal.js")
        self.assertNotRegex(js, r'class="modal[ "-]')
        self.assertIn("cmodal-bg", js)
        self.assertIn("(scope || document.body).appendChild", js)
        self.assertIn("closest('.slotcard')", js)
        self.assertIn(".cmodal-host.scoped", read("style.css"))
        self.assertIn(".focus()", js)

    def test_every_function_taken_from_the_kit_is_imported(self):
        """A missing import is a ReferenceError only in the browser: saving layouts broke when `post` dropped out of
        the sessions view's import line. Every kit export call must be imported or defined in the file."""
        kit = read("ui/kit.js")
        names = re.findall(r"^export (?:async )?(?:function|const|let|class) ([A-Za-z_$][\w$]*)", kit, re.M)
        bad = []
        for root, _, files in os.walk(WEB):
            if "vendor" in root:
                continue
            for n in sorted(files):
                if not n.endswith(".js"):
                    continue
                p = os.path.join(root, n)
                if os.path.abspath(p) == os.path.abspath(os.path.join(WEB, "ui", "kit.js")):
                    continue
                with open(p, encoding="utf-8") as f:
                    t = f.read()
                imps = set()
                for m in re.finditer(r"import\s*\{([^}]*)\}\s*from\s*'/ui/kit\.js'", t, re.S):
                    imps |= {x.strip().split(" as ")[-1].strip() for x in m.group(1).split(",") if x.strip()}
                for name in names:
                    if name in imps or re.search(r"(?:function|const|let|var)\s+" + re.escape(name) + r"\b", t):
                        continue
                    m = re.search(r"(?<![\w.$])" + re.escape(name) + r"\s*\(", t)
                    if m:
                        bad.append("%s:%d %s" % (os.path.relpath(p, WEB), t.count("\n", 0, m.start()) + 1, name))
        self.assertEqual(bad, [], "used from kit.js but not imported: " + ", ".join(bad))

    def test_the_info_mode_is_a_per_slot_switch_that_every_tab_follows(self):
        js = read("views/sessions.js")
        self.assertIn("class=${'k info' + (infoMode ? ' on' : '')}", js)     # the slot header's toggle = the slot's mode only
        self.assertIn("Скрыть информацию", js)
        self.assertIn("onTabInfo(k)", js)                                       # the tab menu toggles the tab's own card, not the slot's switch
        self.assertIn("const cards = new Set((params.f || '')", js)            # per-tab info windows live in the address as f=
        self.assertIn("params.i", js)                                           # the slots in info mode live in the address (`i=02`)
        self.assertNotIn("!slots.includes(card)", js)                           # a tab switch must not pull the slot back to the agent of `&a=`
        self.assertIn("active && !infoOpen", js)                                # the terminal under the info window does not take the focus
        self.assertIn(".slotcard{overflow:hidden}", read("style.css"))

    def test_three_vertical_slots_scheme(self):
        js = read("views/sessions.js")
        self.assertIn("'3v': { n: 3, t: '\"a\" \"b\" \"c\"', a: ['a', 'b', 'c'], l: '▤ 3' }", js)
        self.assertLess(js.index("'3h':"), js.index("'3v':"))      # in the button row right after the three horizontal

    def test_the_tab_strip_scrolls_and_keeps_the_active_tab_visible(self):
        js = read("views/sessions.js")
        self.assertIn("const wheelTabs = e =>", js)                       # mouse wheel over the strip scrolls it sideways
        self.assertIn("e.preventDefault(); el.scrollLeft += d", js)
        self.assertIn("function scrollActiveTabIntoView(tr)", js)
        self.assertIn("tr.querySelector('.tab.on')", js)                  # to the active tab, wherever it is
        self.assertIn("tr.scrollTo({ left, behavior: 'smooth' })", js)
        self.assertIn("ref=${tabsRef} onWheel=${wheelTabs}", js)
        self.assertIn("scrollActiveTabIntoView(tabsRef.current)", js)     # when the active tab / active slot / tabs change
        self.assertIn("new ResizeObserver(() => scrollActiveTabIntoView(el))", js)   # and when the strip changes width
        css = read("style.css")
        # overflow-x:scroll, not auto: the 6px scrollbar slot is reserved in every slot header (transparent track),
        # so a slot whose tabs overflow is not taller than its neighbours and slot windows keep one height
        self.assertIn(".ph .tabs{flex:1;display:flex;gap:2px;overflow-x:scroll;min-width:0;scrollbar-width:thin}", css)
        self.assertNotIn("overflow-x:auto;min-width:0", css)
        self.assertIn(".ph .tabs::-webkit-scrollbar{height:6px}", css)
        self.assertIn("flex:0 0 auto;max-width:100%;min-width:0", css)    # tabs keep their width; the strip scrolls instead

    def test_the_slot_panel_has_an_add_agent_button(self):
        js = read("views/sessions.js")
        self.assertIn("function Panel({ idx, S, by, agents = [],", js)
        self.assertIn("onAdd,", js)
        self.assertIn("agents=${all}", js)                               # the same agent list as the tree on the left
        self.assertIn("onAdd=${n => addToSlot(idx, n)}", js)
        self.assertIn("const addToSlot = (idx, name) =>", js)
        self.assertIn("if (T[idx].tabs.includes(name))", js)              # already a tab here → just select it
        self.assertIn("applyDrop(idx, name)", js)                         # otherwise like dropping the agent into the slot
        self.assertIn("class=${'k add' + (addOpen ? ' on' : '')}", js)
        self.assertIn('title="добавить агента или документ вкладкой в этот слот"', js)
        self.assertLess(js.index("${addBtn}"), js.index("class=${'k info'"))   # next to ⓘ, before it
        self.assertIn('class="menu addmenu"', js)
        self.assertIn('class="addq"', js)
        self.assertIn('placeholder="поиск агента или /путь/к/документу"', js)   # search/filter over the list, or a document path
        self.assertIn("const addList = agents.filter(", js)
        self.assertIn("pickAdd(i.name)", js)
        self.assertIn("}>${addBtn}${addPop}слот ${idx + 1}: пусто", js)   # an empty slot offers «+» too
        css = read("style.css")
        for sel in (".ph .k.add{", ".panel.empty .k.add{", ".menu.addmenu{", ".addmenu .addq{", ".addmenu .it-a{", ".menu .empty-msg{"):
            self.assertIn(sel, css, sel)

    def test_zen_mode_hides_chrome_and_lives_in_the_address(self):
        js = read("views/sessions.js")
        self.assertIn("zen: params.z === '1'", js)                         # state in the address
        self.assertIn("z: p.z || ''", js)                                  # kept by every state write
        self.assertIn("const toggleZen = () =>", js)
        self.assertIn("if (zen) delete p.z; else p.z = '1';", js)
        self.assertIn('id="zen-exit"', js)                                 # the one zen button: always pinned in the bottom-right corner
        self.assertIn("class=${zen ? 'on' : ''}", js)                      # highlighted while zen is on
        self.assertIn("⛶ ${zen ? 'выйти из zen' : 'zen'}", js)
        self.assertNotIn('id="zen-on"', js)                                # no second zen button in the sticky header
        self.assertIn("class=${zen ? 'zen-hide'", js)                      # the sidebar is hidden, not unmounted (zen wins over the collapsed class)
        self.assertIn("'gutter' + (zen ? ' zen-hide' : '')", js)
        self.assertIn("if (document.querySelector('.menu, .cmodal-bg, .slotcard')) return;", js)
        self.assertIn("t.closest('input, textarea, select')", js)          # an open overlay/input takes Esc first
        app = read("app.js")
        self.assertIn("const zen = route.path === '/sessions' && route.params.z === '1';", app)
        self.assertIn("zen && 'zen-hide'", app)                            # the left navigation is hidden too
        css = read("style.css")
        for sel in (".zen-hide{", "#zen-exit{", "#zen-exit.on{", "#stbar{"):
            self.assertIn(sel, css, sel)

    def test_disclosure_chevrons_and_the_header_bar_div(self):
        kit = read("ui/kit.js")
        self.assertIn("export const Chev", kit)                           # one shared svg chevron instead of text triangles
        css = read("style.css")
        self.assertIn(".chev{width:10px;height:10px;", css)
        for f in ("views/sessions.js", "views/usage.js", "views/agent.js"):
            self.assertIn("Chev", read(f), f)
        js = read("views/sessions.js")
        self.assertIn('<div id="stbar">', js)                              # the header buttons have their own bar div
        self.assertIn("#stbar{display:flex", css)
        self.assertNotIn("'▾'", js)
        self.assertNotIn("'▸'", js)
        self.assertNotIn("zen-toggle", js)                                # the zen button uses the same .sidetoggle look

    def test_unread_count_is_a_digit_on_the_inbox_mode_icon(self):
        js = read("views/sessions.js")
        self.assertIn('class="ubc"', js)                                   # the unread count sits on the inbox-mode icon corner
        self.assertIn("hasub", js)
        self.assertNotIn("✉ ${i.unread}", js)                              # no separate envelope badge in the meta row
        css = read("style.css")
        self.assertIn(".ubc{position:absolute;", css)

    def test_quick_access_palette_opens_on_ctrl_alt_p_and_runs_items(self):
        q = read("ui/quick.js")
        k = read("ui/kit.js")
        self.assertIn("Ctrl+Alt+P", q)
        self.assertIn("IS_ELECTRON", q)
        self.assertIn("const isHotkey = isPaletteKey;", q)
        self.assertIn("export const IS_ELECTRON", k)
        self.assertIn("export const isPaletteKey", k)
        self.assertIn("e.ctrlKey", k)
        self.assertIn("e.code === 'KeyP'", k)
        self.assertIn("isPaletteKey(e)", read("views/sessions.js"))        # the terminal iframe uses the same key
        self.assertIn("Ctrl+Shift+P", k)
        self.assertIn("e.preventDefault(); e.stopPropagation(); setOpen(o => !o)", q)
        self.assertIn("addEventListener('quick-open', fromTerm)", q)        # opened from a terminal iframe too
        self.assertIn("e.key === 'ArrowDown'", q)
        self.assertIn("e.key === 'ArrowUp'", q)
        self.assertIn("e.key === 'Enter'", q)                              # runs the selected item
        self.assertIn("e.key === 'Escape'", q)                             # closes
        self.assertIn("fetch('/api/tree')", q)                             # agents of the sessions tree
        self.assertIn("fetch('/api/layouts')", q)                          # saved layouts
        self.assertIn("SCHEMES", q)                                        # slot schemes
        self.assertIn("zen-режим", q)
        self.assertIn("p.a = enc(i.name)", q)                              # agent → its card in a slot
        self.assertIn("class=\"qa-list\"", q)
        self.assertIn("onMouseEnter=${() => setSel(k)}", q)
        self.assertIn('id="qa-bg"', q)
        app = read("app.js")
        self.assertIn("import { QuickAccess } from '/ui/quick.js';", app)
        self.assertIn("<${QuickAccess} route=${route} />", app)
        js = read("views/sessions.js")
        self.assertIn("parent.dispatchEvent(new Event('quick-open'))", js)   # hotkey with focus in the terminal
        self.assertIn("if (isPaletteKey(e)) { e.preventDefault(); e.stopPropagation(); parent.dispatchEvent", js)
        css = read("style.css")
        for sel in ("#qa-bg{", "#qa{", "#qa #qa-q{", "#qa .qa-it{", "#qa .qa-it.on{", "#qa .qa-tag{", "#qa .qa-hint{"):
            self.assertIn(sel, css, sel)

    def test_the_side_panel_collapses_to_a_strip_and_its_state_is_in_the_address(self):
        js = read("views/sessions.js")
        self.assertIn("sideCollapsed: params.sb === '1'", js)             # state in the address, like zen (z=1) and limits (l=1)
        self.assertIn("sb: p.sb || ''", js)                               # kept by every state write
        self.assertIn("const toggleSide = () =>", js)
        self.assertIn("if (sideCollapsed) delete p.sb; else p.sb = '1';", js)
        self.assertIn("zen ? 'zen-hide' : sideCollapsed ? 'side-collapsed' : ''", js)   # zen hides the panel entirely, collapse only shrinks it
        self.assertIn('id="side-off"', js)                                # the collapse button in the sidebar header
        self.assertIn('id="side-on"', js)                                 # the expand button on the strip
        self.assertIn("'gutter' + (zen ? ' zen-hide' : '') + (sideCollapsed ? ' side-hide' : '')", js)   # no gutter while collapsed
        css = read("style.css")
        for sel in ("#side.side-collapsed{", ".sidetoggle{", "#side-on{", ".side-hide{"):
            self.assertIn(sel, css, sel)
        q = read("ui/quick.js")
        self.assertIn("панель слева — свернуть", q)                       # the palette (Ctrl+Alt+P) can collapse it too
        self.assertIn("if (sb) delete p.sb; else p.sb = '1';", q)

    def test_the_sidetop_module_collapses_to_a_compact_row_with_pinned_pieces(self):
        js = read("views/sessions.js")
        self.assertIn("topCollapsed: params.st === '1'", js)              # collapse state in the address, like z=1/sb=1/l=1
        self.assertIn("st: p.st || ''", js)                                # kept by every state write
        self.assertIn("const toggleTop = () =>", js)
        self.assertIn("if (topCollapsed) delete p.st; else p.st = '1';", js)
        self.assertIn("useLocal('ui.stPins', [])", js)                      # pins are a browser preference, like ui.sideW — a link does not carry the author's curation
        self.assertIn("const ST_PIECES = [", js)
        self.assertIn("const togglePin = id =>", js)
        self.assertIn("class=${topCollapsed ? 'top-collapsed' : ''}", js)
        self.assertIn('id="top-on"', js)                                    # the expand button on the compact row
        self.assertIn('id="pins-btn"', js)                                  # the ⋯ pin menu in the module header
        self.assertIn("stPins.includes('side')", js)                        # pinned pieces render as compact chips in the collapsed row
        self.assertNotIn("stPins.includes('zen')", js)                      # zen is pinned in the bottom corner, not in the header
        self.assertIn("stPins.includes('schemes')", js)
        self.assertIn("stPins.includes('lim')", js)
        self.assertIn("stPins.includes('gm')", js)
        self.assertNotIn("stPins.includes('up')", js)                      # «Поднять всех» / «Сжать всех» removed (21.12: not used)
        self.assertNotIn("Поднять всех", js)
        self.assertNotIn("Сжать всех", js)
        self.assertNotIn("upAll", js)
        self.assertNotIn("compactAll", js)
        self.assertIn("const pinMenu = pinsOpen && html", js)               # the ⋯ menu lists the pieces with ☑/☐
        css = read("style.css")
        self.assertNotIn(".upall", css)
        self.assertNotIn(".cmpall", css)
        for sel in ("#sidetop.top-collapsed{", ".menu.pinmenu{"):
            self.assertIn(sel, css, sel)

    def test_the_context_chart_sorts_the_points_of_all_sessions_by_time(self):
        js = read("views/agent.js")
        self.assertIn(".flatMap(c => c.points).sort((a, b) => a[0] - b[0])", js)   # sessions come newest first; uPlot needs x ascending

    def test_the_session_parameters_are_a_folded_block(self):
        js = read("views/agent.js")
        self.assertIn('<details class="card params"><summary>', js)         # no `open` attribute: folded until the person opens it
        self.assertNotIn('<details class="card params" open', js)
        self.assertIn("visible=${cfg} onDirty=${setDirty}", js)              # the form and the params sit in the configuration tab
        self.assertRegex(js, r"onDirty=\$\{setDirty\}[^>]*/><\$\{Params\} p=\$\{a && a\.params\}")

    def test_the_agent_card_shows_the_home_focus_first(self):
        js = read("views/agent.js")
        self.assertIn('id="ct-focus"', js)                                        # the home's focus.md card
        self.assertIn("a.focus", js)
        self.assertIn("focus.md", js)
        ov = js[js.index("const live = !!(a && a.live);"):]
        self.assertLess(ov.index('id="ct-focus"'), ov.index("<b>Сессия</b>"), "focus is the first card of the overview")

    def test_the_actions_are_icon_buttons_in_the_sticky_head(self):
        js = read("views/agent.js")
        head = js[js.index('<div class="dhead">'):js.index("${canCfg && (cfg || seenCfg)")]
        for i in ('id="cfg-save"', 'id="cfg-restart"', 'id="ctl-copy"', 'id="hdr-close"'):
            self.assertIn(i, head, i)
        self.assertIn("💾", head); self.assertIn("⟳", head); self.assertIn("▶", head); self.assertIn("⧉", head); self.assertIn("⏻", head)
        self.assertNotIn("Сохранить<", head)                                    # no text buttons
        css = read("style.css")
        self.assertIn(".drawer .dhead{position:sticky", css)
        self.assertIn(".ibtn{", css)
        cfg = read("views/config.js")
        self.assertIn("const canRun = !!data && !busy;", cfg)                   # ▶ / ⟳ is always available for a loaded session
        self.assertNotIn("Перезапустить с этими настройками</button>", cfg)      # the old text buttons are gone

    def test_the_actions_ask_instead_of_refusing_and_force_means_yes(self):
        js = read("ui/actions.js")
        self.assertIn("show.ask === 'restart'", js)                              # already live → «перезапустить?»
        self.assertIn("show.ask === 'force'", js)                                # not idle → «всё равно?» и --force
        self.assertIn("force: true", js)
        self.assertIn("уже запущена", js)
        self.assertIn("не простаивает", js)
        self.assertIn("return show;", js)                                        # a plain refusal shows as it is, no confirm
        self.assertIn("item.mux === 'bg'", read("views/sessions.js"))            # a live background session has no terminal tab
        self.assertIn('id="bg-to-tab"', read("views/sessions.js"))               # ... but it can be moved into one (aia up)
        self.assertIn("act('up', name, 'Во вкладку')", read("views/sessions.js"))

    def test_the_badges_go_provider_model_context_and_the_tab_fields_include_the_provider(self):
        js = read("views/sessions.js")
        self.assertIn("<span class=\"tcol\">", js)
        self.assertNotIn("noctx=${true}", js)
        self.assertIn(".ph .tab .tcol{display:flex;flex-direction:column", read("style.css"))
        self.assertIn("[['provider', 'провайдер'], ['model', 'модель'], ['ctx', 'контекст %']", js)
        self.assertIn('title="занято окна контекста, %">${i.ctx}%</span>', js)    # just the percent, no «ctx» word
        meta = js[js.index("function Meta("):js.index("// Агент, переезжающий")]
        order = [meta.index('title="провайдер"'), meta.index('title="модель"'), meta.index("Ctx({ i, show })")]
        self.assertEqual(order, sorted(order))
        self.assertNotIn("Ctx({ i: it, show: prefs })", js)                        # no separate ctx under the name
        self.assertIn('<b>${it && it.mark ? it.mark + \' \' : \'\'}${InboxMode({ i: it, show: prefs })}${n}</b><span class="mt tm"><${Meta} i=${it} show=${prefs} />', js)
        self.assertLess(js.index('<span class="tcol">'), js.index('<span class="mt tm"><${Meta} i=${it} show=${prefs} />'))  # all badges: second row under the name
        self.assertLess(js.index("<${Meta} i=${i} />"), js.index('class="mx node"'))  # the remote node plate goes last, under everything else

    def test_drag_reorder_keeps_remote_cards_in_the_rank(self):
        # A remote card is `name@node`; the page's name filter for the saved order must accept everything the server accepts (groups.AGENT),
        # otherwise remote cards drop out of `rank` on each drag and jump to the end of their category.
        import sys
        sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
        from collectors import groups as G
        js = read("views/sessions/groupops.js")
        m = re.search(r"const AGENT_NAME = /(.+)/;", js)
        self.assertTrue(m, "named name filter")
        rx = re.compile(m.group(1).replace("$", r"\Z"))
        for n in ("a", "role-1", "vm-role@vm-node", "x" * 100 + "@node"):
            self.assertTrue(G.AGENT.match(n) and rx.match(n), n)
        self.assertNotIn("/^[A-Za-z0-9._-]{1,60}$/.test(n)", js)

    def test_drag_reorder_keeps_hidden_names_in_the_rank(self):
        import shutil, subprocess
        ops = read("views/sessions/groupops.js")
        self.assertIn("rank: keepHidden(names, gd.rank)", ops)
        self.assertIn("import { keepHidden } from './rank.js';", ops)
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        script = ("import { keepHidden as k } from %r;" % ("file://" + os.path.abspath(os.path.join(WEB, "views", "sessions", "rank.js"))) +
                  "console.log(JSON.stringify([k(['a','b','c'], ['a','r@n','b','c']), k(['a','b'], ['r@n','a','b']), k(['a','b'], ['a','b','r@n','q@n']),"
                  "k(['b','a'], ['a','r@n','b']), k(['a'], null)]))")
        out = subprocess.run([node, "--input-type=module", "-e", script], capture_output=True, text=True, check=True).stdout
        self.assertEqual(out.strip(), '[["a","r@n","b","c"],["r@n","a","b"],["a","b","r@n","q@n"],["b","a","r@n"],["a"]]')

    def test_category_ops_apply_to_the_categories_the_server_has_now(self):
        # A page that stayed open keeps its own copy of the categories while another tab, a script or the API changes
        # them. Every edit is a function of what the server has now: the save re-reads /api/groups, applies the change
        # to it and sends its rev; 409 means someone was faster — read and apply again. The ops are pure, so node runs them.
        import shutil, subprocess
        hooks = read("views/sessions/hooks.js")
        self.assertIn("const cur = await fetch('/api/groups').then(r => r.json());", hooks)
        self.assertIn("const r = await post('/api/groups', { order: next.order, assign: next.assign, rank: next.rank, rev: cur.rev });", hooks)
        self.assertIn("if (r.status === 409) continue;", hooks)
        self.assertNotIn("saveGroups({ ...gd", hooks)                    # no save of this page's own copy
        self.assertIn("watchTopics(['tree'], read)", hooks)              # the page follows the server's categories
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        script = ("import * as G from %r;"
                  "const gd = {order:['a','b'], assign:{x:'a',y:'b'}, rank:['x','y']};"
                  "const fresh = {order:['a','b','c'], assign:{x:'a',y:'b',z:'c'}, rank:['x','y','z']};"
                  "console.log(JSON.stringify(["
                  "G.addGroup(gd,'c').order, G.addGroup(gd,'a'), "
                  "G.renameGroup(gd,'a','c'), G.renameGroup(gd,'a','b'), "
                  "G.deleteGroup(gd,'a'), "
                  "G.moveGroup(gd,'a',1).order, G.moveGroup(gd,'b',1), "
                  "G.moveAgent(fresh, ['x','y','z'], 'y', 'a', null), "
                  "G.moveAgent(gd, ['x','y'], 'y', '', null) "
                  "]));" % ("file://" + os.path.abspath(os.path.join(WEB, "views", "sessions", "groupops.js"))))
        out = subprocess.run([node, "--input-type=module", "-e", script], capture_output=True, text=True, check=True).stdout
        self.assertEqual(out.strip(), json.dumps([
            ["a", "b", "c"], None,
            {"order": ["c", "b"], "assign": {"x": "c", "y": "b"}}, None,
            {"order": ["b"], "assign": {"y": "b"}},
            ["b", "a"], None,
            {"order": ["a", "b", "c"], "assign": {"x": "a", "y": "a", "z": "c"}, "rank": ["x", "y", "z"]},
            {"order": ["a", "b"], "assign": {"x": "a"}, "rank": ["x", "y"]},
        ], separators=(",", ":")))

    def test_the_info_window_exists_only_in_a_slot(self):
        js = read("views/sessions.js")
        self.assertNotIn("drawerwrap", js)                       # no side card any more
        self.assertNotIn("потяните, чтобы изменить ширину карточки", js)
        self.assertIn("const placed = name =>", js)               # opening the info of an agent without a tab places it first
        self.assertIn("openCard(card)", js)                       # ... also when the address names it
        self.assertIn("не запущен — ▶", js)                       # a stopped agent has a slot with the info, not a terminal

    def test_the_head_of_the_info_window_is_sticky(self):
        self.assertEqual(read("views/agent.js").count('class="dhead"'), 2)
        self.assertIn(".drawer .dhead{position:sticky;top:-12px", read("style.css"))

    def test_esc_twice_closes_the_info_window(self):
        js = read("views/sessions.js")
        self.assertIn("e.key !== 'Escape' || e.repeat", js)
        self.assertIn("t - last < 600", js)

    def test_closing_the_info_window_returns_the_input_to_the_terminal(self):
        js = read("views/sessions.js")
        self.assertIn("wasOpen.current && !infoOpen", js)
        self.assertIn("new Event('termrefocus')", js)
        self.assertIn("addEventListener('termrefocus'", js)           # the terminal focuses itself when its slot is active

    def test_a_running_action_never_locks_the_page(self):
        cfg = read("views/config.js")
        self.assertNotIn("m.busy ? m", cfg)                     # the modal closes while a restart runs
        self.assertNotIn("disabled=${modal.busy} onClick=${closeModal}", cfg)
        self.assertIn("track(", cfg)
        self.assertIn("JobsBar", read("app.js"))
        self.assertIn("export function track", read("ui/actions.js"))

    def test_the_provider_is_shown_next_to_the_model_in_the_list_and_the_card(self):
        for f in ("views/sessions.js", "views/agent.js"):
            js = read(f)
            self.assertIn("const provOf =", js, f)
            self.assertIn("AIA_LAUNCHER", js if f != "views/sessions.js" else js)  # the provider is the live session's launcher
            self.assertIn('title="провайдер"', js, f)
        self.assertIn("provOf(i) && html`<span class=\"lc\"", read("views/sessions.js"))

    def test_the_configuration_form_has_the_args_field(self):
        js = read("views/config.js")
        self.assertIn("['args', 'Доп. флаги (args)', 'text']", js)
        self.assertNotIn("'args'", re.search(r"const NO_CLEAR = \[[^\]]*\]", js).group(0))   # the person's extras can be cleared

    def test_switching_the_provider_sets_its_default_or_last_chosen_model(self):
        cfg = read("views/config.js")
        self.assertIn("export const foreignModel", cfg)
        self.assertIn("modelsOf(provider)", cfg)
        self.assertIn("set('model', modelForProvider(val))", cfg)         # not an empty field: the provider's default/last
        self.assertNotIn("set('model', '')", cfg)
        self.assertNotIn("extra: e.value ? [e.value] : []", cfg)          # the other provider's model is not offered
        mf = read("ui/modelfield.js")
        self.assertIn("export const modelForProvider", mf)
        self.assertIn("DEFAULTS[provider]", mf)                            # default model from /api/provider-defaults
        self.assertIn("rememberModel(provider, v)", mf)                    # last chosen per provider, in the browser
        self.assertIn("MODELS[provider] || []).includes(last)", mf)       # only a model of its own list is remembered
        self.assertIn("/api/provider-defaults", read("ui/actions.js"))

    def test_model_and_provider_fields_are_dropdowns_with_an_own_value_escape(self):
        js = read("ui/modelfield.js")
        self.assertNotIn("<datalist", js)
        self.assertIn("другая модель", js)
        self.assertIn("LOADED", js)
        for f in ("views/agent.js", "views/builder.js", "views/config.js"):
            self.assertNotIn("MODELS[", read(f), f)
            self.assertIn("ModelInput", read(f), f)
        self.assertNotRegex(read("views/builder.js"), r'<select id="b-model"')
        for f in ("views/agent.js", "views/builder.js"):
            self.assertIn("ProviderSelect", read(f), f)
            self.assertNotIn("PROVIDERS.map", read(f), f)

    def test_the_limits_block_sits_under_the_layouts_and_its_open_state_is_in_the_address(self):
        js = read("views/sessions.js")
        self.assertLess(js.index('<div id="lay">'), js.index('<div id="lim">'))          # under «Раскладки» in the left column
        self.assertLess(js.index('<div id="lay">'), js.index('${schemeChips}'))         # scheme chips live inside the layouts block
        self.assertLess(js.index('${schemeChips}'), js.index('<div id="lim">'))
        self.assertIn('id="lim-h"', js)                                                  # the collapsible header
        self.assertIn("toggleLimits", js)
        self.assertIn("params.l === '1'", js)                                            # l=1 in the address opens it
        self.assertIn("l: p.l || ''", js)                                                # and survives every state write
        self.assertIn("fetch('/api/limits')", js)
        self.assertIn("LimitRow", js)
        self.assertIn("/ui/limits.js", js)                                               # the shared row: the same in «Расходы»
        lim = read("ui/limits.js")
        self.assertIn("used_percent >= 80", lim)                                         # highlight from 80%
        for what in ("w.resets_at", "r.balances", "r.spend", "r.capacity", "r.status === 'error'", "r.anchor", "fmtAnchor", "r.cost_usd_month"):
            self.assertIn(what, lim, what)
        fmt = lim[lim.index("export const fmtReset"):lim.index("export const fmtAnchor")]
        self.assertIn("'сейчас'", fmt)                                                   # past reset -> now
        for unit in ("'d'", "'h'", "'m'", "'<1m'"):
            self.assertIn(unit, fmt, unit)                                               # relative units only
        self.assertNotIn("toLocaleDateString", fmt)                                      # no calendar date inside fmtReset
        self.assertNotIn("toLocaleTimeString", fmt)
        self.assertIn("w.resets_at * 1000).toLocaleString('ru-RU')", lim)                # exact reset date stays in the tooltip
        css = read("style.css")
        for sel in ("#lim{", ".lim-l{", ".lim-i{", ".lp.w{", ".lp.c{"):
            self.assertIn(sel, css, sel)

    def test_limit_errors_show_the_streak_last_ok_and_attention_section(self):
        lim = read("ui/limits.js")
        self.assertIn("error_count", lim)
        self.assertIn("последний успех", lim)
        att = read("views/attention.js")
        self.assertIn("Лимиты: сбой источника", att)
        self.assertIn("d.limits.map", att)
        self.assertIn("last_ok", att)

    def test_the_proxy_block_is_in_spend_and_its_troubles_in_attention(self):
        js = read("views/usage.js")
        self.assertIn("usePoll('/api/proxy', 30000, null)", js)
        self.assertIn("export function Proxy", js)
        self.assertIn("Прокси-failover", js)
        self.assertIn("daily_usd", js)
        self.assertIn("paused", js)
        self.assertIn("key === 'found'", js)
        self.assertIn("<${Proxy} />", js)
        self.assertGreater(js.index("<${Proxy} />"), js.index("<${DeepSeek} />"))
        att = read("views/attention.js")
        self.assertIn("usePoll('/api/proxy', 15000, null)", att)
        self.assertIn("pxBad", att)
        self.assertIn("px.providers", att)

    def test_the_inbox_mode_badge_sits_on_every_session_row_and_card(self):
        js = read("views/sessions.js")
        self.assertIn("const InboxMode", js)
        self.assertIn("inbox_mode_src", js)
        self.assertIn("i.inbox_mode === 'chat' ? '💬' : '⌨️'", js)                         # an icon, not the word
        self.assertIn("${i.mark ? i.mark + ' ' : ''}${InboxMode({ i })}${i.name}", js)     # right after the status in the row
        self.assertIn("${InboxMode({ i: it, show: prefs })}${n}", js)                      # and on the slot tab (unread digit follows the tab field toggle)
        self.assertNotIn("${Ctx({ i, show })}\n    ${InboxMode({ i })}", js)                # not next to the context any more
        card = read("views/agent.js")
        self.assertIn("a.inbox_mode", card)
        self.assertIn("режим ящика: ", card)
        css = read("style.css")
        for sel in (".ibm{", ".ibm.cli{", ".ibm.auto{", ".ibm.ic{", ".ibm.ic.auto{"):
            self.assertIn(sel, css, sel)

    def test_the_global_inbox_mode_switch_is_in_the_sessions_sidebar(self):
        js = read("views/sessions.js")
        self.assertIn("const GM_VALUES = ['off', 'cli', 'auto', 'chat'];", js)
        self.assertIn('id="gm"', js)
        self.assertIn("fetch('/api/session-mode')", js)                                  # current value, polled every 15 s
        self.assertIn("post('/api/session-mode', { value: v })", js)
        self.assertIn("gm.value === v ? ' on' : ''", js)                                  # the current value is marked
        self.assertIn("Режим ящика", js)
        css = read("style.css")
        for sel in ("#gm{", ".gm-h{", ".gm-v{", ".gm-v.on{"):
            self.assertIn(sel, css, sel)

    def test_the_usage_tab_shows_providers_and_subscriptions_with_one_period(self):
        js = read("views/usage.js")
        self.assertIn("const DAYS = [1, 3, 7, 14, 30];", js)                              # one period for providers and models
        self.assertIn("const expanded = p ? p.split(',').filter(Boolean) : [];", js)      # expanded providers are listed in the address
        self.assertIn("open=${expanded.includes(x.alias)}", js)                           # a row is collapsed by default
        self.assertIn("expanded.filter(x => x !== a) : [...expanded, a]", js)             # expanding one does not collapse another
        self.assertIn("const SORTS = [['spend', 'по расходу'], ['alias', 'по имени'], ['week', 'по неделе'], ['requests', 'по ответам'], ['manual', 'вручную']];", js)
        self.assertIn("so: (patch.so != null ? patch.so : sort) === 'spend' ? '' :", js)  # sort key in the address
        self.assertIn("useLocal('ui.provOrder', [])", js)                                 # manual order kept in the browser
        self.assertIn("draggable=${true}", js)                                            # manual drag of a row by its grip
        self.assertIn("/api/usage-providers?days=${days}", js)
        self.assertIn("/api/usage-provider?alias=", js)                                   # a card shows its detail (models, days, peak)
        self.assertNotIn("/api/usage-compare", js)                                        # the DeepSeek-by-subscription block is gone
        self.assertNotIn("function Compare", js)
        self.assertIn("output_cost_usd", js)                                              # money of output tokens in each provider card
        self.assertIn("/api/provider-sessions", js)                                       # live sessions on each provider
        self.assertIn("pv-sess", js)
        self.assertIn("encodeURIComponent(n)", js)
        self.assertIn("params.p) || ''", js)
        self.assertIn("usePoll('/api/limits', 60000, null)", js)
        self.assertIn("usePoll('/api/provider-sessions', 60000, null)", js)
        self.assertIn("export function Providers", js)
        self.assertIn("ProviderRow", js)
        self.assertIn("const COLS = ['', 'подписка', 'семья', 'доля', '5h', 'week', 'month', 'другие окна', 'ответы · $', 'сессии'];", js)   # column headers
        self.assertIn("<${ProviderCols} />", js)
        self.assertIn("устарело", js)                                                      # last known numbers on a failed source
        css = read("style.css")
        tmpl = "grid-template-columns:1.5em 9em 4.5em 4.5em 11em 11em 11em auto 1fr 4.5em;"
        self.assertIn(".pv-head{display:grid;" + tmpl, css)                                # the header and the rows share one grid
        self.assertIn(".pv-cols{display:grid;" + tmpl, css)
        self.assertIn("font-size:var(--fs-base);color:var(--dim)}.pv-cols span{white-space:nowrap;font-size:var(--fs-sm)}", css)   # em widths on the base font, labels small
        self.assertIn("/ui/limits.js", js)                                                # the same limit row as in Sessions
        self.assertIn("p.models", js)                                                     # models inside the provider
        self.assertIn("'cost_usd' in p", js)
        self.assertIn("p.share_pct", js)
        self.assertIn("usePoll('/api/deepseek', 60000, null)", js)                        # DeepSeek block stays
        self.assertIn("ModelSpend", js)                                                   # and the by-model spend
        self.assertIn("usage.localhost", js)                                              # and the dashboard frame
        self.assertGreater(js.index("<${Roles} days=${days} />"), js.index("usage.localhost"))   # agents (roles) at the very bottom
        models = js[js.index("export function Models"):js.index("export function Usage")]
        self.assertNotIn("seg", models)                                                   # Models has no period chips of its own
        self.assertNotIn("setDays", models)
        css = read("style.css")
        for sel in (".pv-list{", ".pv-row{", ".pv-sort{", ".pv-grip{", ".pv-row-b{", ".pv-head{", ".pv-cols{", ".pv-use{", ".pv-models{", ".pv-sess{", ".pv-sess-n{"):
            self.assertIn(sel, css, sel)

    def test_role_spend_shows_money_and_the_percent_of_the_subscription_limit(self):
        usage = read("views/usage.js")
        self.assertIn("/api/usage-roles?days=${days}", usage)             # roles block on the «Расходы» tab
        self.assertIn("function Roles({ days })", usage)
        self.assertIn("% подписки", usage)
        self.assertIn("limitPct(x.p.limit_pct)", usage)
        self.assertIn("'cost_usd' in x.p", usage)
        agent = read("views/agent.js")
        self.assertIn("r.providers", agent)                                # the agent card takes its providers from /api/role
        self.assertIn("limitStr(p.limit_pct)", agent)
        self.assertIn("'cost_usd' in p", agent)
        self.assertIn("доля роли в лимите подписки", agent)
        with open(os.path.join(WEB, "..", "server.py"), encoding="utf-8") as f:
            srv = f.read()
        self.assertIn('"/api/usage-roles": get_usage_roles', srv)
        self.assertIn('"usage-roles"', srv)                                # and its cache drops on a usage event

    def test_ui_system_tokens_live_in_the_root_and_rules_use_them(self):
        css = read("style.css")
        root = css[css.index(":root{"):css.index("}", css.index(":root{"))]
        for tok in ("--bg:", "--side:", "--line:", "--fg:", "--dim:", "--hover:", "--hover-strong:",
                    "--accent:", "--accent-strong:", "--sel:", "--status-work:", "--status-wait:",
                    "--status-idle:", "--bad:", "--ok:", "--sp-1:", "--sp-4:", "--r-0:", "--r-sm:",
                    "--fs-base:", "--fs-sm:", "--fs-md:", "--font-ui:", "--font-mono:", "--ctl-h:"):
            self.assertIn(tok, root, tok)                                  # colours, spacing, radii, fonts, control heights
        body = css[css.index("}", css.index(":root{")) + 1:]
        for tok in ("var(--bg)", "var(--line)", "var(--fg)", "var(--hover)", "var(--accent)", "var(--sel)",
                    "var(--sp-", "var(--fs-", "var(--r-", "var(--ctl-h)"):
            self.assertIn(tok, body, tok)                                  # rules are written in tokens
        for old in ("#2a2d2e", "#04395e", "#0078d4", "#37373d", "#252526", "#2b2b2b", "#f14c4c"):
            self.assertNotIn(old, body, old)                               # old hard-coded colours live only in the token block

    def test_ui_kit_components_are_shared_classes_and_all_sections_use_them(self):
        css = read("style.css")
        for sel in (".btn{", ".ibtn{", ".icon-btn{", ".field,", ".chip,.sc,.gm-v{", ".badge{", ".card{", ".menu-it{"):
            self.assertIn(sel, css, sel)
        sessions = read("views/sessions.js")
        self.assertIn('class="menu-it"', sessions)                         # menu items
        self.assertIn('class="field"', sessions)                           # search input
        self.assertIn("'mx badge ' + i.mux", sessions)                     # badges
        self.assertIn('<span class="bd badge s-waiting_you">', sessions)
        self.assertIn('class="btn inline" id="bg-to-tab"', sessions)       # text button, not an icon one
        agent = read("views/agent.js")
        self.assertIn('class="ibtn"', agent)                               # header action icons are square icon buttons
        self.assertIn('<div class="err">', agent)                          # status colour by class, not inline
        self.assertIn('class="field"', agent)
        self.assertIn('class="tag badge"', agent)
        builder = read("views/builder.js")
        self.assertIn('class="btn inline"', builder)
        self.assertIn('class="field"', builder)
        self.assertIn('class="res"', builder)
        self.assertNotIn("#f14c4c", builder)                               # no hard-coded error colour
        config = read("views/config.js")
        self.assertIn('class="btn inline"', config)
        self.assertIn('class="field"', config)
        self.assertIn('class="tag warn badge"', config)
        self.assertIn("lp badge", read("ui/limits.js"))
        self.assertIn("lp badge", read("views/usage.js"))
        self.assertIn('class="field"', read("ui/modelfield.js"))
        self.assertIn("qa-tag badge", read("ui/quick.js"))
        self.assertIn("ub badge", read("views/attention.js"))
        self.assertIn("bd badge bad", read("app.js"))

    def test_the_slot_add_and_info_buttons_share_one_icon_button_class_and_height(self):
        js = read("views/sessions.js")
        self.assertIn("class=${'k add' + (addOpen ? ' on' : '')}", js)
        self.assertIn("class=${'k info' + (infoMode ? ' on' : '')}", js)
        css = read("style.css")
        self.assertIn(".ph .k,.panel.empty .k.add{width:var(--ctl-h);padding:0;flex:0 0 auto;font-size:var(--fs-base);line-height:1}", css)
        for sel in (".ph .k.add{", ".ph .k.info{"):
            self.assertIn(sel, css, sel)
        for sel in (".ph .k.add{", ".ph .k.info{"):
            rule = css[css.index(sel):css.index("}", css.index(sel))]
            self.assertIn("flex:0 0 auto", rule)
            for bad in ("padding", "height", "font-size", "width"):
                self.assertNotIn(bad, rule, sel + bad)                     # neither overrides the shared square size
        self.assertIn(".panel.empty .k.add{position:absolute;top:var(--sp-3);right:var(--sp-3)}", css)


    def test_document_tabs_live_in_the_slot_tab_strip_and_open_from_a_doc_link(self):
        js = read("views/sessions.js")
        for s in ("const DOC_P = 'doc~';", "const docTok = p => DOC_P + b64u(", "const isDoc = t =>", "const docPathOf = t =>",
                  "const docLabel = t =>", "function DocTab({ path, onOpenDoc })", "import { md } from '/ui/md.js';",
                  "'/api/doc?path=' + enc(path) + '&node=' + enc(node)", "const docLink = route.params.doc ? dec(route.params.doc) : '';",
                  "if (docLink) place(docTok(docLink));", "const addIsDoc = addRaw.startsWith('/') || addRaw.startsWith('~/');",
                  "открыть документ: ${addRaw}", "dtab ? html`<${DocTab} key=${name} path=${docPathOf(name)} onOpenDoc=${p => onAdd(docTok(p))} />`",
                  "infoOpen && !dtab && html`<div class=\"slotcard\"", "dangerouslySetInnerHTML=${{ __html: md(content, path) }}",
                  "a.getAttribute('data-doc')"):
            self.assertIn(s, js, s)
        self.assertIn("!isDoc(menu.n) && html`<div class=\"menu-it\"", js)                 # doc tabs skip agent-only menu items
        mjs = read("ui/md.js")
        for s in ("export const esc = s =>", "export function resolve(base, href)", "export function md(src, base = '')",
                  "data-doc=", "md-code", "md-tbl"):
            self.assertIn(s, mjs, s)
        css = read("style.css")
        for sel in (".doc{", ".doc-meta{", ".doc-pre{", ".md pre.md-code{", ".dot.docd{"):
            self.assertIn(sel, css, sel)
        with open(os.path.join(WEB, "..", "server.py"), encoding="utf-8") as f:
            srv = f.read()
        self.assertIn('"/api/doc": get_doc', srv)
        self.assertIn('cdoc.read(unquote(q.get("path", "")))', srv)

    def test_search_active_slot_and_card_period_are_in_the_address(self):
        st = read("views/sessions/state.js")
        self.assertIn("export const KEEP = ['q', 'as', 'd'];", st)
        self.assertIn("q: p.q || '', as: p.as || '', d: p.d || ''", st)                # every state write keeps them
        self.assertIn("setQuery = v => replaceParams({ q: v ? enc(v) : '' })", st)
        self.assertIn("setActiveSlot = i => replaceParams({ as: i ? String(i) : '' })", st)
        sess = read("views/sessions.js")
        self.assertIn("readActive(route.params, T.length)", sess)
        self.assertNotIn("const [q, setQ]", sess)                                      # no page-local copy of the search or the active slot
        self.assertNotIn("const [active, setActive]", sess)
        self.assertNotIn("setQ(", read("views/sessions/filters.js"))
        agent = read("views/agent.js")
        self.assertIn("DAYS.includes(+route.params.d)", agent)
        self.assertNotIn("useState(3)", agent)

    def test_the_sessions_page_is_split_into_parts(self):
        parts = sorted(os.listdir(os.path.join(WEB, "views", "sessions")))
        self.assertEqual(parts, ["card.js", "docview.js", "filters.js", "groupops.js", "hooks.js", "links.js", "list.js", "meta.js", "newagent.js", "osc52.js", "rank.js", "slot.js", "state.js", "term.js"])
        with open(os.path.join(WEB, "views", "sessions.js"), encoding="utf-8") as f:
            self.assertLess(len(f.read().splitlines()), 200)                           # the page itself only composes the parts

    def test_the_agent_section_is_collapsed_by_default_and_its_open_state_is_in_the_address(self):
        sec = read("views/agentsec.js")
        self.assertIn("const open = route.params.ag === '1';", sec)                      # URL = state: &ag=1
        self.assertIn("ag: open ? '' : '1'", sec)                                          # collapsed by default, not written when closed
        self.assertIn("usePoll(open ?", sec)                                               # nothing is fetched while it is closed
        self.assertIn("/api/agent/view?name=", sec)
        self.assertIn("post('/api/agent/set'", sec)                                        # the manifest goes through the core's one write path
        self.assertIn("action: 'config', name, changes: { ['plugins.' + key]: value }", sec)   # the session switch: the existing session-settings POST
        self.assertNotIn("/api/agent/plugin", sec)
        self.assertIn('id="ag-fallback"', sec)                                             # the provider chain and the current move: a read-only line
        for word in ("Запасные провайдеры", "переехала с"):
            self.assertIn(word, sec)
        for word in ("в агенте", "в сессии", "Проход агентов", "provider: 'провайдер'", "agent: 'агент'", "session: 'сессия'"):
            self.assertIn(word, sec)
        self.assertIn("ag: p.ag || ''", read("views/sessions/state.js"))                    # survives every state write
        self.assertIn("<${AgentSection} key=${name} name=${name} />", read("views/agent.js"))
        self.assertIn("url === '/api/agent/set'", read("ui/kit.js"))

    def test_the_settings_rows_say_own_or_from_the_agent_and_offer_make_default_only_with_a_manifest(self):
        cfg = read("views/config.js")
        self.assertIn("session: 'своё', agent: 'из агента'", cfg)
        self.assertIn("AGENT_KEY = k => k === 'tiers' || k === 'window' || k === 'model' || k.startsWith('ping.')", cfg)
        self.assertIn("hasManifest && AGENT_KEY(k) && e.own != null", cfg)               # a flat role gets no button (L6b)
        self.assertIn("сделать умолчанием агента", cfg)
        self.assertIn("'session.' + k", cfg)
        self.assertNotIn("завести агента", cfg)
        self.assertIn("завести агента", read("views/agentsec.js"))                         # L6b: a flat role gets the adopt button in the agent section, not in the settings rows

    def test_a_flat_role_gets_the_adopt_button_and_the_new_agent_form_is_url_state(self):
        sec = read("views/agentsec.js")
        self.assertIn("post('/api/agent/adopt', { name })", sec)
        self.assertIn('id="ag-adopt"', sec)
        self.assertLess(sec.index('id="ag-nomanifest"'), sec.index('id="ag-adopt"'))   # only in the no-manifest branch
        self.assertGreater(sec.index('id="ag-adopt"'), sec.index("!hasManifest"))
        self.assertLess(sec.index('id="ag-adopt"'), sec.index("id=\"ag-state\""))
        form = read("views/sessions/newagent.js")
        self.assertIn("post('/api/agent/create'", form)
        for word in ("Новый агент", "Имя агента", "Что делает агент", "Провайдер", "Модель", "Желаемое состояние", "Сон ночью", "Плагины", "Создать", "Отмена"):
            self.assertIn(word, form)
        flt = read("views/sessions/filters.js")
        self.assertIn("route.params.nw === '1'", flt)                                   # URL = state: &nw=1
        self.assertIn("p.nw = '1'", flt)
        self.assertIn("nw: p.nw || ''", read("views/sessions/state.js"))                # survives every state write
        self.assertIn("delete p.nw", form)                                              # closing drops it from the address
        kit = read("ui/kit.js")
        self.assertIn("url === '/api/agent/adopt'", kit)
        self.assertIn("url === '/api/agent/create'", kit)

    def test_the_panels_text_calls_the_five_minute_pass_the_agents_pass(self):
        for rel in ("views/agentsec.js", "views/config.js", "views/agent.js", "app.js"):
            self.assertNotRegex(read(rel).lower(), r"диспетчер|dispatcher")

    def test_a_terminal_path_link_opens_a_file_overlay_and_esc_returns_to_the_same_terminal(self):
        js = read("views/sessions.js")                                              # sessions.js + all of views/sessions/*.js
        for s in ("import { attachLinks, routeWindowOpen } from '/views/sessions/links.js';", "attachLinks(t, () => linkCtx.current)",
                  "onOpen=${(p, l) => onOpenOv && onOpenOv(p, l)}", "cwd=${item.cwd || ''}"):
            self.assertIn(s, js, s)
        for s in ("export function findLinks(text, cwd = '')", "export function attachLinks(term, get)",
                  "registerLinkProvider", "provideLinks", "absPath(cwd, body)", "file://"):
            self.assertIn(s, read("views/sessions/links.js"), s)
        for s in ("export function DocOverlay({ ov, node = '', top = 34, onClose, onNav, onToTab })",
                  "iframe терминала не размонтируется", "← Назад", "e.key !== 'Escape'", "addEventListener('keydown', h, true)",
                  "dispatchEvent(new Event('termrefocus'))", "doc-ov-src", "Исходник", "Просмотр", "doc-ov-tab", "renderMermaid(box.current)",
                  "scrollIntoView({ block: 'center' })", "data-ln=${i + 1}", "onOpenDoc(a.getAttribute('data-doc'), +(a.getAttribute('data-line') || 0))"):
            self.assertIn(s, read("views/sessions/docview.js"), s)
        # the overlay is drawn over the mounted terminal in the same slot; the terminal is not swapped out for it
        self.assertIn("${ov && !dtab && item && !infoOpen && html`<${DocOverlay} ov=${ov}", js)
        self.assertIn("ready ? html`<${Term} key=${name} item=${item}", js)
        self.assertIn("const ovTok = ({ slot = 0, src = 0, line = 0, path = '', agent = '' } = {})", read("views/sessions/state.js"))
        self.assertIn("const parseOv = s =>", read("views/sessions/state.js"))
        self.assertIn("ov: p.ov || ''", read("views/sessions/state.js"))               # survives every state write
        for s in ("const closeOv = () => replaceParams({ ov: '' });", "const openOv = (idx, path, line = 0) =>",
                  "if (ov && ov.slot === idx) closeOv();", "onCloseOv=${closeOv} onNavOv=${navOv}"):
            self.assertIn(s, read("views/sessions.js"), s)
        css = read("style.css")
        for sel in (".doc-ov{", ".doc-ov .doc{", ".doc-src{", ".doc-src .ls.hl{", ".md pre.md-mermaid{", ".md pre.md-mermaid.md-mermaid-done{"):
            self.assertIn(sel, css, sel)

    def test_terminal_links_recognise_paths_relative_to_the_session_cwd_with_line_numbers(self):
        """findLinks is pure JS: run it in node over the path shapes an agent prints in a terminal line."""
        import shutil, subprocess
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        path = os.path.join(WEB, "views", "sessions", "links.js")
        script = ("import { findLinks, absPath } from %r;\n"
                  "const out = [\n"
                  "  findLinks('see /home/u/p/mp/role-files.md then', '/home/u/p/mp').map(f => [f.raw, f.path, f.line]),\n"
                  "  findLinks('открой docs/guide.md:34 и src/a.py', '/work/repo').map(f => [f.raw, f.path, f.line]),\n"
                  "  findLinks('role-files.md, context.md:7; ~/notes/a.md and ./b.md ../c.md', '/w').map(f => [f.raw, f.path, f.line]),\n"
                  "  findLinks('url https://example.com/a/b.md and http://x.y/z:12', '/w').map(f => f.raw),\n"
                  "  findLinks('file:///home/u/a/b.py:7 ok', '').map(f => [f.raw, f.path, f.line]),\n"
                  "  findLinks('/compact /tmp 1/2 e.g. v1.2 agents.localhost', '/w').map(f => f.raw),\n"
                  "  [absPath('/a/b/c', '../d.md'), absPath('/a/b', './x.md'), absPath('', 'rel.md'), absPath('/a/b', '~/q.md')],\n"
                  "];\n"
                  "console.log(JSON.stringify(out));\n") % ("file://" + path,)
        out = subprocess.run([node, "--input-type=module", "-e", script], capture_output=True, text=True, check=True).stdout
        got = json.loads(out)
        self.assertEqual(got[0], [["/home/u/p/mp/role-files.md", "/home/u/p/mp/role-files.md", 0]])
        self.assertEqual(got[1], [["docs/guide.md", "/work/repo/docs/guide.md", 34], ["src/a.py", "/work/repo/src/a.py", 0]])
        self.assertEqual(got[2], [["role-files.md", "/w/role-files.md", 0], ["context.md", "/w/context.md", 7],
                                  ["~/notes/a.md", "~/notes/a.md", 0], ["./b.md", "/w/b.md", 0], ["../c.md", "/c.md", 0]])
        self.assertEqual(got[3], [])                                               # http(s) stays with ttyd's WebLinksAddon
        self.assertEqual(got[4], [["/home/u/a/b.py", "/home/u/a/b.py", 7]])         # file:/// -> the path itself
        self.assertEqual(got[5], [])                                               # slash commands and prose are not files
        self.assertEqual(got[6], ["/a/b/d.md", "/a/b/x.md", "", "~/q.md"])

    def test_links_clicked_in_the_panel_open_through_api_open(self):
        lk = read("views/sessions/links.js")
        for s in ("export async function openLink(url)", "'/api/open'", "export function routeWindowOpen(w)",
                  "location: { set href(u) { openLink(String(u)); }", "w.__aiaOpenRouted"):
            self.assertIn(s, lk, s)
        tm = read("views/sessions/term.js")
        for s in ("import { attachLinks, routeWindowOpen } from '/views/sessions/links.js';", "routeWindowOpen(f.current.contentWindow)"):
            self.assertIn(s, tm, s)
        dv = read("views/sessions/docview.js")
        for s in ("import { openLink } from '/views/sessions/links.js';", "/^https?:/i.test(h || '')", "openLink(h)"):
            self.assertIn(s, dv, s)
        ag = read("views/agent.js")
        for s in ("import { openLink } from '/views/sessions/links.js';", "const linkText = s =>", "linkText(e.text)", "openLink(url)"):
            self.assertIn(s, ag, s)
        sv = open(os.path.join(WEB, "..", "server.py"), encoding="utf-8").read()
        self.assertIn('"/api/open": post_open', sv)
        self.assertIn("openlink.open_url(", sv)

    def test_markdown_draws_mermaid_and_keeps_line_anchors(self):
        import hashlib
        mjs = read("ui/md.js")
        for s in ("md-mermaid", "lang === 'mermaid'", "#L(\\d+)$", "data-line="):
            self.assertIn(s, mjs, s)
        mm = read("ui/mermaid.js")
        for s in ("/vendor/mermaid.min.js", "securityLevel: 'strict'", "renderMermaid(root)",
                  "m.parse(src, { suppressErrors: true })", "m.render(", "md-mermaid-err", "mmd-err"):
            self.assertIn(s, mm, s)
        vend = os.path.join(WEB, "vendor", "mermaid.min.js")
        self.assertTrue(os.path.isfile(vend))
        sums = open(os.path.join(WEB, "vendor", "SHA256SUMS"), encoding="utf-8").read()
        self.assertIn(hashlib.sha256(open(vend, "rb").read()).hexdigest() + "  mermaid.min.js", sums)
        self.assertIn("mermaid 11.4.1", open(os.path.join(WEB, "vendor", "README.md"), encoding="utf-8").read())
        with open(os.path.join(WEB, "..", "collectors", "doc.py"), encoding="utf-8") as f:
            doc = f.read()
        self.assertIn("def read_remote(node, path)", doc)
        self.assertIn('"/api/doc": get_doc', open(os.path.join(WEB, "..", "server.py"), encoding="utf-8").read())


if __name__ == "__main__":
    unittest.main()
