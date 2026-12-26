"""An answer given outside the terminal (chat, panel) is typed into the open question dialog of the session.

The bridge ai-most records an AskUserQuestion dialog and mirrors it into chat; a press on the card only changes its
registry (`aimost ask show`), the dialog stays open. The PreToolUse hook `aia-hook ask-watch` starts one detached watcher
per dialog (`aia ask watch`), which polls that registry and, once the question is answered elsewhere, presses the keys.

Nothing is pressed unless the screen shows exactly THIS dialog: the dialog's frame at the bottom of the screen, the
question's text and the option labels and descriptions of one of its parts (compared without whitespace: the TUI wraps
lines). The screen is read again before every key and after it. `aia ask once` is the same for sessions that run without the
hook: one pass over the answered questions of the bridge (`aia dispatch once` runs it with `ask_answer.dispatch`).
The log carries the question id, the tool id and the
outcome only — never the question or the answer. The screens are those of Claude Code 2.1.358.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import unicodedata
from typing import List, Optional

from . import config, locks, procs, state

TOOL = "AskUserQuestion"
LOG = "ask-answer"
MAX_TEXT = 1500          # a longer free text may not fit the screen, and what is not seen cannot be verified
MULTI_NOTE = "Several may be chosen"  # the bridge appends its own hint to a multi-select part's text
MAX_STEPS = 60
SCREEN_WAIT = 4.0        # seconds for the screen to change after a key
LOCK_WAIT = 5.0
ONCE_MAX_AGE = 24 * 3600  # `aia ask once` looks at questions asked within this

RULE = re.compile(r"^\s*─{10,}")
OPTION = re.compile(r"^  (❯| ) (\d+)\. (?:\[(✔| )\] )?(.*)$")
BUTTON = re.compile(r"^  (❯| )\s{3,}(Submit|Next)\s*$")
MORE = re.compile(r"^\s*[↑↓] \d+ more lines?\s*$")
PLACEHOLDER = re.compile(r"^Typesomething(else)?\.?$")
ANSWERED_MARK = re.compile(r"\s+✔\s*$")


def nows(text: str) -> str:
    return "".join(str(text or "").split())


class Option:
    def __init__(self, cursor: bool, checked: Optional[bool], first: str):
        self.cursor, self.checked, self.lines = cursor, checked, [first]

    @property
    def block(self) -> str:
        """Label (with its wrapped lines) and description, without whitespace."""
        return nows("".join(self.lines))


class Dialog:
    def __init__(self, header: str, body: str, options: List[Option], button: Optional[bool]):
        self.header, self.body, self.options, self.button = header, body, options, button

    @property
    def tabbed(self) -> bool:
        return "Submit" in self.header

    @property
    def multi(self) -> bool:
        return any(o.checked is not None for o in self.options)

    @property
    def review(self) -> bool:
        return self.tabbed and [o.block for o in self.options] == ["Submitanswers", "Cancel"]

    @property
    def cursor(self) -> int:
        """Index of the row under `❯`: the options, then the Submit / Next row; -1 — none."""
        for i, o in enumerate(self.options):
            if o.cursor:
                return i
        return len(self.options) if self.button else -1


def parse(screen: Optional[str]) -> Optional[Dialog]:
    """The question dialog at the bottom of the screen, or None: an input line, a running turn, anything else."""
    lines = (screen or "").replace("\xa0", " ").splitlines()
    foot = next((i for i in range(len(lines) - 1, -1, -1) if "to navigate" in lines[i]), None)
    if foot is None:
        return None
    end = next((i for i in range(foot + 1, len(lines)) if RULE.match(lines[i])), len(lines))
    if "esctocancel" not in nows("".join(lines[foot:end])).lower():
        return None
    if any(l.strip() and not RULE.match(l) for l in lines[end:]):  # something below: not an open dialog
        return None
    top = next((i for i in range(foot - 1, -1, -1) if RULE.match(lines[i])), None)
    if top is None:
        return None
    region = [l.rstrip() for l in lines[top + 1:foot] if l.strip() and not MORE.match(l)]
    if len(region) < 2:
        return None
    header, body, options, button = region[0].strip(), [], [], None
    for line in region[1:]:
        m = OPTION.match(line)
        if m and int(m.group(2)) == len(options) + 1:
            checked = None if m.group(3) is None else m.group(3) == "✔"
            options.append(Option(m.group(1) == "❯", checked, ANSWERED_MARK.sub("", m.group(4))))
            continue
        b = BUTTON.match(line) if options and options[0].checked is not None else None
        if b:
            button = b.group(1) == "❯"
            continue
        if options:
            options[-1].lines.append(line.strip())
        else:
            body.append(re.sub(r"^\s*│", "", line).strip())
    if not options:
        return None
    return Dialog(header, nows("".join(body)), options, button)


class Part:
    """One question of the record's spec (ai-most `mirror.dialog_spec`)."""

    def __init__(self, raw: dict):
        self.multi = bool(raw.get("multi"))
        self.title = str(raw.get("title") or "")
        text = str(raw.get("text") or "")
        if self.multi:
            text = text.split(MULTI_NOTE)[0]
        self.question = nows(text) or nows(self.title)
        self.cut = not text.strip() and self.title.endswith("…")
        explain = list(raw.get("explain") or [])
        self.labels: List[List[str]] = []  # the forms a label may have: the full one of a shortened button
        self.blocks: List[set] = []        # what the dialog may show under one number
        for i, label in enumerate(str(o) for o in raw.get("options") or []):
            mean = str(explain[i]) if i < len(explain) else ""
            forms, blocks = [label], {nows(label + mean)}
            if label.endswith("…") and mean.startswith(label[:-1]):
                pieces = mean.split(" — ")
                forms += [" — ".join(pieces[:n]) for n in range(1, len(pieces) + 1)
                          if " — ".join(pieces[:n]).startswith(label[:-1])]
                blocks |= {nows(" — ".join(pieces[:n]) + " — ".join(pieces[n:])) for n in range(1, len(pieces) + 1)}
            self.labels.append(forms)
            self.blocks.append(blocks)

    def shows(self, d: Dialog) -> bool:
        if d.review or d.multi != self.multi or len(d.options) != len(self.labels) + 1:
            return False
        if not (d.body == self.question or (self.cut and d.body.startswith(self.question[:-1]))):
            return False
        return all(d.options[i].block in self.blocks[i] for i in range(len(self.labels)))

    def index(self, value: str) -> Optional[int]:
        want = nows(value)
        return next((i for i, forms in enumerate(self.labels) if any(nows(f) == want for f in forms)), None)


def clean_text(text: str) -> str:
    """One line without control characters: a newline or an escape typed into the dialog would act as a key."""
    text = "".join(" " if unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") else c for c in str(text))
    return " ".join(text.split())


def _split_labels(part: Part, value: str) -> Optional[list]:
    """`a, c` → [0, 2] when the whole value is a list of different option labels; else None."""
    def walk(rest: str, used: tuple):
        for i, forms in enumerate(part.labels):
            if i in used:
                continue
            for f in sorted(forms, key=len, reverse=True):
                if rest == f:
                    return list(used) + [i]
                if rest.startswith(f + ", "):
                    got = walk(rest[len(f) + 2:], used + (i,))
                    if got:
                        return got
        return None
    return walk(value.strip(), ())


class Want:
    """What one part is to be answered with: option indexes and / or a free text."""

    def __init__(self, part: Part, value: str):
        i = part.index(value)
        many = _split_labels(part, value) if part.multi and i is None else None
        self.picks = sorted(many) if many else ([i] if i is not None else [])
        self.text = "" if self.picks else clean_text(value)

    def review_pattern(self, part: Part) -> str:
        """Regex of this answer on the review screen (without whitespace)."""
        items = ["(?:%s)" % "|".join(re.escape(nows(f)) for f in part.labels[i]) for i in self.picks]
        if self.text:
            items.append(re.escape(nows(self.text)))
        return ",".join(items)


class _Stop(Exception):
    pass


class Typist:
    """Answers the open dialog of one question. `term`: `screen()` → text or None, `key(name)`, `text(str)`."""

    def __init__(self, term, spec_parts: list, answer: dict, wait: float = SCREEN_WAIT, pause: float = 0.2):
        self.term, self.wait, self.pause = term, wait, pause
        self.parts = [Part(p) for p in spec_parts]
        self.wants = [Want(p, str(answer.get(str(n)) or "")) for n, p in enumerate(self.parts, 1)]
        self.done: set = set()
        self.pressed = False

    def read(self) -> Optional[Dialog]:
        return parse(self.term.screen())

    def which(self, d: Optional[Dialog]):
        """"review", the index of the part on screen, or None — not this question."""
        if d is None or d.tabbed != (len(self.parts) > 1):
            return None
        if d.review:
            return "review" if all(nows(p.title) in nows(d.header) for p in self.parts) else None
        hits = [k for k, p in enumerate(self.parts) if p.shows(d)]
        return next((k for k in hits if k not in self.done), hits[0]) if hits else None

    def _press(self, at, expect, key: str = "", text: str = "") -> Optional[Dialog]:
        """One key (or one typed text), only while the screen shows `at`; waits until `expect(dialog)` holds."""
        if self.which(self.read()) != at:
            raise _Stop("the screen changed before a key")
        self.pressed = True
        if not (self.term.text(text) if text else self.term.key(key)):
            raise _Stop("the key was not sent")
        end = time.monotonic() + self.wait
        while True:
            d = self.read()
            if expect(d):
                return d
            if time.monotonic() >= end:
                raise _Stop("the screen did not change as expected")
            time.sleep(self.pause)

    def _move(self, k: int, row: int) -> Dialog:
        d = self.read()
        while True:
            if self.which(d) != k or d.cursor < 0:
                raise _Stop("no cursor in the dialog")
            cur = d.cursor
            if cur == row:
                return d
            step = 1 if row > cur else -1
            d = self._press(k, lambda x: self.which(x) == k and x.cursor == cur + step, "Down" if step > 0 else "Up")

    def _left_part(self, k: int):
        return lambda d: d is None or self.which(d) not in (k, None)

    def _row_text(self, d: Dialog) -> str:
        """What is typed in the "Type something" row, "" — nothing."""
        block = d.options[-1].block
        return "" if PLACEHOLDER.match(block) else block

    def _type(self, k: int, row: int, text: str) -> None:
        d = self._move(k, row)
        if not self._row_text(d):
            self._press(k, lambda x: self.which(x) == k and self._row_text(x) == nows(text), text=text)

    def answer_part(self, k: int, d: Dialog) -> None:
        part, want = self.parts[k], self.wants[k]
        other = len(part.labels)
        if self._row_text(d) not in ("", nows(want.text)):
            raise _Stop("another text is typed in the dialog")
        if not part.multi:
            if want.text:
                self._type(k, other, want.text)
                self._press(k, self._left_part(k), "Enter")
            else:
                if d.cursor == other:  # a digit typed into the text row would become text
                    self._move(k, other - 1)
                self._press(k, self._left_part(k), str(want.picks[0] + 1))
            return
        if d.cursor == other:
            d = self._move(k, other - 1)
        for i in range(other):
            on = i in want.picks
            if d.options[i].checked != on:
                d = self._press(k, lambda x, i=i, on=on: self.which(x) == k and x.options[i].checked == on, str(i + 1))
        if want.text:
            self._type(k, other, want.text)
            d = self.read()
            if self.which(d) != k or not d.options[other].checked:
                raise _Stop("the typed text is not checked")
        elif d.options[other].checked:
            d = self._press(k, lambda x: self.which(x) == k and not x.options[other].checked, str(other + 1))
        self._move(k, other + 1)
        self._press(k, self._left_part(k), "Enter")

    def review_matches(self, d: Dialog) -> bool:
        rx = "".join(re.escape(nows(p.title) + ":") + w.review_pattern(p) for p, w in zip(self.parts, self.wants))
        return re.fullmatch(rx, d.body) is not None

    def run(self) -> str:
        """"typed" — the dialog took the answer; "no-dialog" — the screen is not this question (nothing pressed);
        "stopped: …" — keys were pressed and then the screen was not what was expected."""
        if any(not w.picks and not w.text for w in self.wants):
            return "stopped: an answer is empty"
        if any(len(w.text) > MAX_TEXT for w in self.wants):
            return "stopped: the free text is too long to verify"
        try:
            for _ in range(MAX_STEPS):
                d = self.read()
                if d is None and self.pressed:
                    end = time.monotonic() + self.pause * 3
                    while d is None and time.monotonic() < end:
                        time.sleep(self.pause)
                        d = self.read()
                    if d is None:
                        if len(self.parts) == 1 and self.done:
                            return "typed"
                        raise _Stop("the dialog is gone before its end")
                at = self.which(d)
                if at is None:
                    if self.pressed:
                        raise _Stop("another screen")
                    return "no-dialog"
                if at == "review":
                    if len(self.done) < len(self.parts):
                        self._press(at, lambda x: self.which(x) not in (at, None), "Left")
                        continue
                    if not self.review_matches(d):
                        raise _Stop("the review shows other answers")
                    self._press(at, lambda x: x is None, "1")
                    return "typed"
                if at in self.done:
                    back = any(j < at for j in range(len(self.parts)) if j not in self.done)
                    self._press(at, lambda x: self.which(x) not in (at, None), "Left" if back else "Right")
                    continue
                self.done.add(at)
                self.answer_part(at, d)
            raise _Stop("too many steps")
        except _Stop as e:
            return "stopped: %s" % e


class PaneTerm:
    """The session's own tmux pane (from the environment of its process)."""

    KEYS = ("Up", "Down", "Left", "Right", "Enter")

    def __init__(self, adapter, pane: str):
        self.adapter, self.pane = adapter, pane

    def screen(self) -> Optional[str]:
        # in copy mode the keys would go to tmux, not to the dialog
        if (self.adapter.run(["display-message", "-p", "-t", self.pane, "#{pane_in_mode}"]) or "").strip() != "0":
            return None
        return self.adapter.screen("", self.pane)

    def key(self, name: str) -> bool:
        if name in self.KEYS:
            return self.adapter.send_key("", self.pane, name)
        return self.adapter.write("", self.pane, name)

    def text(self, text: str) -> bool:
        return self.adapter.type_text("", self.pane, text)


def pane_term(cfg: dict, pid: int) -> Optional[PaneTerm]:
    from . import terminal
    env = procs.environ(pid)
    name = terminal.detect(env, (cfg.get("terminal") or {}).get("adapter", ""), pid)
    pane = terminal.pane_of(name, env) if name else ""
    if not pane:
        return None
    return PaneTerm(terminal.get(name, cfg, terminal.server_of(name, env)), pane)


def _aimost_json(args: list) -> Optional[dict]:
    from . import deliver
    bridge = deliver.aimost()
    if not bridge:
        return None
    try:
        r = subprocess.run([bridge] + args + ["--json"], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                           timeout=30)
        d = json.loads(r.stdout) if r.returncode == 0 else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return d if isinstance(d, dict) else None


def find_record(role: str, tool: str) -> str:
    """The question id of dialog `tool`, "" — not recorded (yet)."""
    d = _aimost_json(["ask", "ls"] + (["--role", role] if role else []))
    rows = (d or {}).get("questions")
    for r in rows if isinstance(rows, list) else []:
        if isinstance(r, dict) and r.get("tool") == tool and r.get("q"):
            return str(r["q"])
    return ""


class Transcript:
    """Whether the transcript already has the tool_result of the dialog (read incrementally)."""

    def __init__(self, path: str, tool: str):
        self.path, self.tool, self.pos, self.done = path, tool, 0, False
        self.used = False  # the dialog's tool call is in this transcript

    def has_result(self) -> bool:
        if self.done or not self.path:
            return self.done
        try:
            with open(self.path, "rb") as f:
                f.seek(self.pos)
                data = f.read()
        except OSError:
            return False
        cut = data.rfind(b"\n") + 1
        self.pos += cut
        for line in data[:cut].splitlines():
            if self.tool.encode() not in line:
                continue
            self.used = True
            if b"tool_result" not in line:
                continue
            try:
                content = (json.loads(line).get("message") or {}).get("content")
            except (ValueError, AttributeError):
                continue
            if isinstance(content, list) and any(
                    isinstance(b, dict) and b.get("type") == "tool_result" and b.get("tool_use_id") == self.tool
                    for b in content):
                self.done = True
        return self.done


def _complete(rec: dict) -> Optional[tuple]:
    """(parts, answer) of a record answered elsewhere with every part, else None."""
    if rec.get("state") != "answered" or rec.get("where") not in ("chat", "panel"):
        return None
    parts = (rec.get("spec") or {}).get("parts")
    answer = rec.get("answer")
    if not parts or not isinstance(answer, dict):
        return None
    return (parts, answer) if all(str(n) in answer for n in range(1, len(parts) + 1)) else None


def watch(cfg: dict, tool: str, pid: int, start: str, transcript: str, role: str, name: str,
          term=None, sleep=time.sleep) -> str:
    """Poll the question of one dialog until it ends; type an answer given elsewhere. Returns the outcome."""
    conf = cfg.get("ask_answer") or {}
    poll, tries = max(float(conf.get("poll", 3)), 0.05), max(int(conf.get("tries", 5)), 1)
    deadline = time.monotonic() + float(conf.get("max_hours", 24)) * 3600
    seen = Transcript(transcript, tool)
    q, failed, typed, polls = "", 0, False, 0

    def end(outcome: str) -> str:
        state.log(LOG, "q=%s tool=%s %s" % (q or "-", tool, outcome))
        return outcome

    while True:
        if seen.has_result():
            return end("answered from outside" if typed else "dialog closed")
        if not procs.alive(pid) or (start and procs.start(pid) != start):
            return end("session gone")
        if time.monotonic() >= deadline:
            return end("expired")
        rec = None
        if not q:
            # every tenth miss asks all roles: the session's role name may differ from the bridge's
            q = find_record("" if polls % 10 == 9 else role, tool)
            polls += 1
        if q:
            rec = _aimost_json(["ask", "show", q])
        if rec:
            if rec.get("state") == "cancelled":
                return end("cancelled")
            if rec.get("where") == "terminal":
                return end("answered in the terminal")
            got = _complete(rec)
            if got and not typed:
                term = term or pane_term(cfg, pid)
                if term is None:
                    return end("no pane: nothing pressed")
                outcome = _type_locked(name, term, got[0], got[1])
                if outcome == "typed":
                    typed = True
                    end("typed")
                else:
                    failed += 1
                    state.log(LOG, "q=%s tool=%s try %d/%d %s" % (q, tool, failed, tries, outcome))
                    if failed >= tries:
                        return end("gave up")
        sleep(poll)


def _type_locked(name: str, term, parts: list, answer: dict, wait: Optional[float] = None) -> str:
    try:      # nobody else types into this session meanwhile (idle compaction, restart)
        with locks.session(name, LOCK_WAIT if wait is None else wait, "answering the question dialog of " + name):
            return Typist(term, parts, answer).run()
    except locks.Busy:
        return "stopped: the session is locked by another action"
    except Exception as e:  # a watcher never dies of one try; no text of the question in the log
        return "stopped: %s" % type(e).__name__


def _answered_elsewhere(now: float) -> list:
    """The bridge's recent dialog questions that have their whole answer from chat or a panel."""
    d = _aimost_json(["ask", "ls"])
    rows = (d or {}).get("questions")
    out = []
    for r in rows if isinstance(rows, list) else []:
        if not isinstance(r, dict) or r.get("asked") != "terminal" or not (r.get("q") and r.get("tool")):
            continue
        at = r.get("at")
        if isinstance(at, (int, float)) and now - at / 1000 <= ONCE_MAX_AGE and _complete(r):
            out.append(r)
    return out


def _once_one(cfg: dict, rec: dict, rows: dict, dry: bool) -> str:
    """The verdict on one answered question; presses the keys unless `dry`."""
    from . import claude, recipe
    sid, tool = str(rec.get("session") or ""), str(rec["tool"])
    row = rows.get(sid)
    if not row:
        return "no live session"
    term = pane_term(cfg, int(row["pid"]))
    if term is None:
        return "no pane"
    parts, answer = _complete(rec)
    typist = Typist(term, parts, answer)
    if typist.which(typist.read()) is None:
        return "no-dialog"
    seen = Transcript(claude.transcript(sid) or "", tool)
    if seen.has_result():
        return "dialog closed"
    if not seen.used:  # the same words on the screen may be a later question
        return "no transcript of the dialog"
    if dry:
        return "watched" if locks.holder("ask-" + tool) else "would type"
    name = str((recipe.find_by_sid(sid) or {}).get("name") or row.get("name") or sid)
    try:  # the lock of the dialog's watcher: the two never press together
        with locks.held("ask-" + tool, 0, "answering a question dialog"):
            outcome = _type_locked(name, term, parts, answer, wait=0)
    except locks.Busy:
        return "watched"
    state.log(LOG, "q=%s tool=%s once: %s" % (rec["q"], tool, outcome))
    return outcome


def once(cfg: dict, dry: bool = False, now: Optional[float] = None) -> list:
    """One pass over the questions answered elsewhere: [(q, verdict)]."""
    from . import claude
    # an idle or a busy session has no open dialog; with none left the bridge (and its server) is not asked at all, so the
    # pass is cheap enough for every minute
    rows = {r.get("sessionId"): r for r in claude.agents()
            if r.get("pid") and r.get("kind") != "background" and r.get("status") not in ("idle", "busy")}
    recs = _answered_elsewhere(state.now() if now is None else now) if rows else []
    out = []
    for rec in recs:
        try:
            verdict = _once_one(cfg, rec, rows, dry)
        except Exception as e:  # one question never hides the next; no text of it in the log
            verdict = "stopped: %s" % type(e).__name__
            state.log(LOG, "q=%s once: %s" % (rec["q"], verdict))
        out.append((str(rec["q"]), verdict))
    return out


def hook(data: dict) -> None:
    """PreToolUse of AskUserQuestion: start the watcher of this dialog and return at once, with no output."""
    from . import ask_guard, claude, deliver, recipe
    tool, sid = str(data.get("tool_use_id") or ""), str(data.get("session_id") or "")
    if data.get("tool_name") != TOOL or data.get("agent_id") or "turn_id" in data or not tool or not sid:
        return
    cfg = config.load(data.get("cwd") or None)
    if not (cfg.get("ask_answer") or {}).get("enabled", True):
        return
    # outside tmux there is no pane to type into
    if not os.environ.get("TMUX_PANE") or not deliver.aimost() or ask_guard._no_person(data):
        return
    pid = procs.claude_ancestor()
    if not pid:
        return
    name = str((recipe.find_by_sid(sid) or {}).get("name") or claude.session_title(sid) or "")
    role = os.environ.get("AIMOST_ROLE") or name
    args = [sys.executable, "-m", "aia", "ask", "watch", "--tool", tool, "--pid", str(pid),
            "--start", procs.start(pid), "--transcript", str(data.get("transcript_path") or ""),
            "--role", role, "--name", name or sid, "--cwd", str(data.get("cwd") or "")]
    env = dict(os.environ)
    src = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env["PYTHONPATH"] = src + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True, env=env)


def main(argv: list) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="aia ask", description="answer an open question dialog from chat")
    sub = ap.add_subparsers(dest="command", required=True)
    o = sub.add_parser("once", help="one pass over the questions answered in chat or a panel")
    o.add_argument("--dry-run", action="store_true", help="print the verdicts, press nothing")
    w = sub.add_parser("watch", help="the watcher of one dialog (started by the hook)")
    w.add_argument("--tool", required=True)
    w.add_argument("--pid", type=int, required=True)
    for flag in ("--start", "--transcript", "--role", "--name", "--cwd"):
        w.add_argument(flag, default="")
    a = ap.parse_args(argv)
    if a.command == "once":
        for q, verdict in once(config.load(), a.dry_run):
            print("%s %s" % (q, verdict))
        return 0
    cfg = config.load(a.cwd or None)
    try:
        with locks.held("ask-" + a.tool, 0, "watching a question dialog"):
            try:
                watch(cfg, a.tool, a.pid, a.start, a.transcript, a.role, a.name or a.tool)
            finally:  # one dialog, one tool id: the lock file is not used again
                try:
                    os.unlink(locks.lock_path("ask-" + a.tool))
                except OSError:
                    pass
    except locks.Busy:
        return 0
    return 0
