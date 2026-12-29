"""Session status of a tree item: a stable ASCII CODE is the protocol value, Russian text is only for the view.

`item["status"]` is one of `CODES`; `item["status_text"]` is its Russian label (added once, in `decorate`, for clients
that cannot translate). The web maps the code to a label in `web/ui/kit.js` (`statusLabel`) and to a CSS class
(`statusClass`); nothing compares a label. Neutral words of `aia node tree` (`working`, `waiting-you`, …) map to codes
through `from_node`. Test: tests/test_status.py.
"""
WORKING, WAITING_YOU, IDLE, WAITING_OTHERS, STOPPED, UNKNOWN = "working", "waiting_you", "idle", "waiting_others", "stopped", "unknown"
CODES = (WORKING, WAITING_YOU, IDLE, WAITING_OTHERS, STOPPED, UNKNOWN)

TEXT = {WORKING: "работает", WAITING_YOU: "ждёт вас", IDLE: "простой", WAITING_OTHERS: "ждёт других", STOPPED: "не запущен", UNKNOWN: "—"}
MARK = {WORKING: "🔨", WAITING_YOU: "✋", IDLE: "💤", WAITING_OTHERS: "⏳"}      # the tmux window-name mark of a code
OF_MARK = {m: c for c, m in MARK.items()}
_NODE = {"working": WORKING, "waiting-you": WAITING_YOU, "idle": IDLE, "waiting-others": WAITING_OTHERS}


def of_mark(mark):
    """Code of a window-name mark; `unknown` when the mark is empty or foreign."""
    return OF_MARK.get(mark, UNKNOWN)


def from_node(word):
    """Code of a neutral status word of `aia node tree --json`; `unknown` for anything else."""
    return _NODE.get(word, UNKNOWN)


def text(code):
    return TEXT.get(code, TEXT[UNKNOWN])


def label(item):
    """The Russian label of an item's status for a text row; None when the item has no status."""
    if not item.get("status"):
        return None
    return item.get("status_text") or text(item["status"])


def decorate(item):
    """Add `status_text` (Russian) beside the code; an item with a foreign status becomes `unknown`."""
    if item.get("status") not in CODES:
        item["status"] = UNKNOWN
    item["status_text"] = TEXT[item["status"]]
    return item


def put_facts(it, launcher, d):
    """Put what an adapter window reveals on a tree item (shared by mcode, codex, opencode): launcher, and whatever is known of
    status (a code), model, context, tokens, idle time and detail. A missing fact leaves the item's value alone."""
    it["launcher"] = launcher
    if d.get("status"):
        it["status"] = d["status"]
        it["mark"] = MARK.get(d["status"], it.get("mark", ""))
    if d.get("model"):
        it["model"] = d["model"]
    if d.get("ctx") is not None:
        it["ctx"] = d["ctx"]
    if d.get("detail"):
        it["detail"] = d["detail"]
    if d.get("idle") is not None:
        it["idle"] = d["idle"]
    if d.get("tokens") is not None:
        it["tokens"] = d["tokens"]
    if d.get("ctx_window") is not None:
        it["ctx_window"] = d["ctx_window"]      # the window size of the harness's rollout (the tmux `window` key is the pane)
    return it
