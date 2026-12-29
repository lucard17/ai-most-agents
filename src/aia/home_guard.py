"""Home guard — the named work homes of a project and the session's pinned home (docs/hooks-and-work-home.md).

Off until config `home.guard_dir` names the project-relative folder where named homes live (e.g. `temp` of the mp
workspace). Then three hook events work together:

session-start — list the living homes (`<guard_dir>/<name>/<passport>`, touched within `home.guard_fresh_days`,
                newest first, at most `home.guard_max_listed`) and the session's current pin;
prompt        — an owner's phrase pins a home (`пин папки temp/<имя>`, «работаем в temp/…», `/pin`) or unpins it
                («сними пин», `unpin`); pinning injects the home's passport head; another session's message or a
                background-task notice is never an owner's phrase;
pre-tool      — while a home is pinned, a write (Edit/Write/NotebookEdit file_path, or a writing Bash command) into
                the guard folder outside the pinned home is refused: `<guard_dir>/sessions/**`, a new top-level home
                folder that is not an owned role/session home, or a path with `..`. A new owned home is let through
                with a reminder to write its passport. Reading is never touched; no pin — silent.

The pin is stored in `{data}/home-guard/<session_id>` (relative path from the project root).
Every hook exits 0; output only as hook JSON on stdout.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import time
from typing import List, Optional, Tuple

from . import config, recipe, state

SEP = {";", "&&", "||", "|", "&", "(", ")", "|&"}
REDIR = {">", ">>", ">|", "&>", "&>>"}
ALL_ARGS = {"mkdir", "touch", "tee"}
LAST_ARG = {"mv", "cp", "rsync", "install", "ln"}
WRITE_RE = re.compile(r"(>|>>|\bmkdir\b|\bmv\b|\bcp\b|\btee\b|\btouch\b|\brsync\b|\binstall\b)")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
SKIP_HOMES = {"sessions", "agent-state"}
NON_OWNER_PREFIXES = ("<cross-session-message", "Another Claude session sent a message:",
                      "<task-notification>", "[SYSTEM NOTIFICATION")

_UNPIN = re.compile(r"(^|[^а-яё])(сними|снять|убери|убрать|сбрось|сбросить|отмени|отменить|выключи|выключить) *(пин|дом)"
                    r"|unpin|без *пина", re.I)
_NOT_UNPIN = re.compile(r"(^|[^а-яё])не *[а-яё]* *(пин|дом)", re.I)
_PIN_ASK_SRC = r"(пин|закреп|фиксир)[а-я]* *(папк|дом|каталог)|работаем *в *{d}/|папка *сессии|/pin"


def settings(cfg: dict) -> Optional[dict]:
    """The guard settings when `home.guard_dir` is set, else None (the guard is off)."""
    d = str(cfg.get("home", {}).get("guard_dir") or "").strip().strip("/")
    if not d:
        return None
    fresh = cfg["home"].get("guard_fresh_days")
    listed = cfg["home"].get("guard_max_listed")
    return {"dir": d, "passport": str(cfg["home"].get("guard_passport") or "CLAUDE.md"),
            "fresh_days": fresh if isinstance(fresh, int) and fresh > 0 else 45,
            "max_listed": listed if isinstance(listed, int) and listed > 0 else 12}


def _root(cfg: dict, cwd: str = "") -> str:
    return str(cfg.get("_root") or cwd or os.getcwd())


def _emit(event: str, text: str) -> None:
    print(json.dumps({"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}))


def _deny(text: str) -> None:
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                             "permissionDecisionReason": text}}))


def _valid_sid(sid: str) -> bool:
    return bool(sid) and "/" not in sid and "\\" not in sid and sid not in (".", "..")


def pin_file(sid: str) -> str:
    return os.path.join(state.data_dir("home-guard"), sid)


def pin_of(sid: str) -> str:
    """Relative path of the pinned home (`<guard_dir>/<name>`), or ""."""
    if not _valid_sid(sid):
        return ""
    try:
        with open(pin_file(sid), encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return ""
    p = lines[0].strip() if lines else ""
    return p if p and ".." not in p.split("/") else ""


def set_pin(sid: str, rel: str) -> None:
    if not _valid_sid(sid):
        return
    path = pin_file(sid)
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write("%s\n# pinned %s by the owner's explicit phrase\n# unpin: «сними пин»\n" % (rel, time.strftime("%Y-%m-%d %H:%M")))
        os.replace(tmp, path)
    except OSError:
        pass


def clear_pin(sid: str) -> None:
    if _valid_sid(sid):
        try:
            os.unlink(pin_file(sid))
        except OSError:
            pass


def session_name(sid: str, cfg: dict) -> str:
    """The session's name: the recipe by id (a scan of small files), else »/rename» title of the transcript."""
    try:
        rec = recipe.find_by_sid(sid) if sid else None
        if rec and rec.get("name"):
            return str(rec["name"])
    except Exception:
        pass
    try:
        from . import claude
        return str(claude.session_title(sid) or "") if sid else ""
    except Exception:
        return ""


def is_owned_home(name: str, root: str, sid: str, cfg: dict) -> bool:
    """A role (`<root>/.claude/agents/<name>.md` or ~/.claude/agents/<name>.md) or the session's own name."""
    if not NAME_RE.match(name):
        return False
    if os.path.isfile(os.path.join(root, ".claude", "agents", name + ".md")):
        return True
    if os.path.isfile(os.path.expanduser("~/.claude/agents/" + name + ".md")):
        return True
    return bool(sid) and session_name(sid, cfg) == name


def _desc(passport: str) -> str:
    for line in passport.splitlines():
        m = re.match(r"^\*\*Что(?:\s+это)?[.:]\*\*\s*(.*)$", line.strip())
        if m:
            return m.group(1)[:110]
    for line in passport.splitlines():
        if line.startswith("# "):
            return line[2:].strip()[:110]
    return ""


def list_homes(g: dict, root: str) -> Tuple[List[Tuple[str, str]], int]:
    """Living homes under the guard folder: [(relpath, description)], total count (relpath is `<dir>/<name>`)."""
    base = os.path.join(root, g["dir"])
    found: List[Tuple[float, str, str]] = []
    now = time.time()
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return [], 0
    for name in names:
        if name in SKIP_HOMES:
            continue
        d = os.path.join(base, name)
        p = os.path.join(d, g["passport"])
        if not os.path.isdir(d) or not os.path.isfile(p):
            continue
        try:
            mt = max(os.stat(p).st_mtime, os.stat(d).st_mtime)
        except OSError:
            continue
        if now - mt > g["fresh_days"] * 86400:
            continue
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                desc = _desc(f.read(2000))
        except OSError:
            desc = ""
        found.append((mt, g["dir"] + "/" + name, desc))
    found.sort(key=lambda x: (-x[0], x[1]))
    return [(rel, desc) for _, rel, desc in found[:g["max_listed"]]], len(found)


def start_text(cfg: dict, sid: str, data: dict) -> str:
    """SessionStart text: living homes and the current pin; "" when the guard is off or no living home exists."""
    g = settings(cfg)
    if not g:
        return ""
    root = _root(cfg, str(data.get("cwd") or ""))
    homes, total = list_homes(g, root)
    if not total:
        return ""
    out = ["Living work homes in %s/ (<passport>, touched within %d days, newest first):" % (g["dir"], g["fresh_days"]), ""]
    for rel, desc in homes:
        out.append("  · %s — %s" % (rel, desc or "no description"))
    if total > len(homes):
        out.append("  · …and %d more — full list: ls %s/" % (total - len(homes), g["dir"]))
    out.append("")
    out.append("Cross-session work goes into its own home, not into %s/sessions/ and not into a new top-level folder. "
               "Before writing there, read the folder's %s: it carries the conventions and pointers to the canon." % (g["dir"], g["passport"]))
    out.append("Pin the session's home with «пин папки %s/<name>» (now a write outside the pinned home is refused)." % g["dir"])
    cur = pin_of(sid)
    if cur:
        out.append("")
        out.append("Current pin of this session: %s" % cur)
    return "\n".join(out)


def _is_owner_prompt(prompt: str) -> bool:
    p = prompt.lstrip()
    return not any(p.startswith(pre) for pre in NON_OWNER_PREFIXES)


def _find_pin_target(prompt: str, g: dict, root: str, sid: str, cfg: dict) -> Tuple[str, bool]:
    """(relative path, is_new_owned_home) of the home the phrase names; ("", False) when nothing matched."""
    d = g["dir"]
    pat = re.escape(d)
    # 1) an existing relative path `<dir>/<name>[/…]` in the phrase
    for cand in sorted(set(re.findall(pat + r"/[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)?", prompt))):
        if os.path.isdir(os.path.join(root, cand)):
            return cand, False
    # 2) a role's or the session's own home not created yet (name must be exactly a role/session name)
    for cand in sorted(set(re.findall(pat + r"/[A-Za-z0-9._-]+", prompt))):
        if "/" in cand[len(d) + 1:]:
            continue
        name = cand[len(d) + 1:]
        if is_owned_home(name, root, sid, cfg):
            return cand, True
    # 3) a bare word naming an existing folder in the guard dir
    for cand in sorted(set(re.findall(r"[A-Za-z0-9][A-Za-z0-9._-]{2,}", prompt))):
        if os.path.isdir(os.path.join(root, d, cand)):
            return d + "/" + cand, False
    return "", False


def prompt_text(cfg: dict, data: dict) -> str:
    """UserPromptSubmit text for a pin/unpin phrase of the owner; "" otherwise."""
    prompt = str(data.get("prompt") or "")
    if not prompt:
        return ""
    g = settings(cfg)
    if not g:
        return ""
    if not _is_owner_prompt(prompt):
        return ""
    sid = str(data.get("session_id") or "")
    root = _root(cfg, str(data.get("cwd") or ""))
    # unpin is checked first: «сними пин папки» contains both words
    if _UNPIN.search(prompt) and not _NOT_UNPIN.search(prompt):
        had = bool(pin_of(sid))
        clear_pin(sid)
        if had:
            return ("PIN REMOVED. Writes in %s/ are no longer restricted; the layout rule is the canon "
                    "(docs/hooks-and-work-home.md of ai-most-agents, work home)." % g["dir"])
        return ""
    if not re.search(_PIN_ASK_SRC.replace("{d}", re.escape(g["dir"])), prompt, re.I):
        return ""
    target, newhome = _find_pin_target(prompt, g, root, sid, cfg)
    if not target:
        return ("PIN NOT SET: the request names no existing folder under %s/."
                "\nName it as a path — «пин папки %s/<name>». Living homes are listed at session start; a home that "
                "does not exist yet must first be created together with its %s (what · why · status · pointers to canon)."
                % (g["dir"], g["dir"], g["passport"]))
    set_pin(sid, target)
    pfile = os.path.join(root, target, g["passport"])
    conventions = ""
    if os.path.isfile(pfile):
        try:
            with open(pfile, encoding="utf-8", errors="replace") as f:
                conventions = f.read(4000)
        except OSError:
            conventions = ""
    msg = ["WORK HOME PINNED: %s" % target, ""]
    msg.append("Everything that outlives the session — measurements, probes, questions to the owner, the journal — goes "
               "there. Writing into %s/sessions/** and creating a new top-level folder in %s/ are now refused. "
               "Unpin: «сними пин»." % (g["dir"], g["dir"]))
    if newhome:
        msg.append("")
        msg.append("The folder %s does not exist yet — it is a role's or the session's home and the pin is set to it. "
                   "Create it first: mkdir -p %s and %s/%s (what · why · status and date · where the secret is · "
                   "pointers to canon)." % (target, target, target, g["passport"]))
    elif conventions:
        msg.append("")
        msg.append("CONVENTIONS OF THIS FOLDER (%s/%s) — read before the first write, do not duplicate knowledge:" % (target, g["passport"]))
        msg.append("")
        msg.append(conventions.rstrip("\n"))
    else:
        msg.append("")
        msg.append("⚠ The folder has NO %s. It is required for a cross-session folder: what · why we keep it · status "
                   "and date · where the secret is · pointers to canon. Create it as the first action." % g["passport"])
    return "\n".join(msg)


def _strip_heredocs(cmd: str) -> str:
    """Drop heredoc bodies — they are data, not paths; the opening line stays (the real redirect target is there)."""
    out, mark = [], ""
    for line in cmd.splitlines():
        if mark:
            if re.match(r"^[ \t]*" + re.escape(mark) + r"[ \t]*$", line):
                mark = ""
            continue
        out.append(line)
        m = re.search(r"<<-?[ \t]*['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?", line)
        if m:
            mark = m.group(1)
    return "\n".join(out)


def _bash_targets(cmd: str, root: str, d: str) -> List[str]:
    """Paths that are write targets of the Bash command, relative to the project root."""
    scan = _strip_heredocs(cmd).replace(root.rstrip("/") + "/", "")
    out: List[str] = []

    def segment(words: List[str]) -> None:
        while words and (re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", words[0]) or words[0] in ("sudo", "env", "command")):
            words = words[1:]
        if not words:
            return
        verb = words[0].rsplit("/", 1)[-1]
        args = words[1:]
        if verb in ALL_ARGS:
            out.extend(a for a in args if not a.startswith("-"))
        elif verb in LAST_ARG:
            if "-t" in args and args.index("-t") + 1 < len(args):
                out.append(args[args.index("-t") + 1])
            plain = [a for a in args if not a.startswith("-")]
            if plain:
                out.append(plain[-1])

    for line in scan.splitlines():
        try:
            lx = shlex.shlex(line, posix=True, punctuation_chars=";&|()<>")
            lx.whitespace_split = True
            toks = list(lx)
        except ValueError:
            out.extend(re.findall(r"(?:^|[^A-Za-z0-9._/-])(?:\./)?" + re.escape(d) + r"/[A-Za-z0-9._/-]+", line))
            continue
        words: List[str] = []
        i = 0
        while i < len(toks):
            t = toks[i]
            if t and set(t) <= set("<>&") and t not in ("&", "&&"):
                if t in REDIR and i + 1 < len(toks):
                    out.append(toks[i + 1])
                i += 2
                continue
            if t in SEP or set(t) <= set(";&|()"):
                segment(words)
                words = []
            elif re.fullmatch(r"\d+", t) and i + 1 < len(toks) and toks[i + 1].startswith(">"):
                pass
            else:
                words.append(t)
            i += 1
        segment(words)
    res = []
    pat = re.compile(r"(?:^|[^A-Za-z0-9._/-])(?:\./)?(" + re.escape(d) + r"/[A-Za-z0-9._/-]+)")
    for t in out:
        m = pat.search(t)
        if m:
            res.append(m.group(1))
    return sorted(set(res))


def check_write(g: dict, root: str, home: str, targets: List[str], sid: str, cfg: dict) -> Tuple[str, str, str]:
    """Classify write targets: (violation, kind, reminder). kind: dotdot | sessions | newtop | ""."""
    newhomes, passports = [], []
    for t in targets:
        if not t:
            continue
        rel = t
        if rel.startswith("./"):
            rel = rel[2:]
        d = g["dir"]
        if not (rel == d or rel.startswith(d + "/")):
            continue
        if "/../" in "/" + rel + "/":
            return rel, "dotdot", ""
        if rel == home or rel.startswith(home + "/"):
            continue
        if rel.startswith(d + "/sessions/"):
            return rel, "sessions", ""
        top = rel[len(d) + 1:].split("/", 1)[0] if rel.startswith(d + "/") else ""
        if top and not os.path.exists(os.path.join(root, d, top)):
            if is_owned_home(top, root, sid, cfg):
                nh = d + "/" + top
                if nh not in newhomes:
                    newhomes.append(nh)
                if rel == nh + "/" + g["passport"]:
                    passports.append(nh)
                continue
            return rel, "newtop", ""
    need = [nh for nh in newhomes if nh not in passports]
    if need:
        reminder = ("New role/session home: %s (home guard let it through at pin %s). Following the work-home rule, "
                    "the next write is %s: what · why · status and date · where the secret is · pointers to canon."
                    % (", ".join(newhomes), home, ", ".join(nh + "/" + g["passport"] for nh in need)))
        return "", "", reminder
    return "", "", ""


def violation_text(g: dict, home: str, violation: str, kind: str) -> str:
    out = ["WRITE OUTSIDE THE PINNED HOME (home guard)", "",
           "  session home: %s" % home, "  write target: %s" % violation, ""]
    if kind == "dotdot":
        out.append("The path has «..»: the top and the home are taken from the path text, and %s/<role>/../x would create "
                   "a new folder under the name of a role's home. Write the path without «..»." % g["dir"])
    elif kind == "sessions":
        out.append("%s/sessions/ is the scratch folder, cleaned by age. Knowledge that outlives the session "
                   "(measurement, probe, question to the owner, journal) does not live there." % g["dir"])
    else:
        out.append("This is a NEW top-level folder in %s/ while a home is already declared. A second home for one work "
                   "is scattered knowledge: the canon stops being one, and the next reader finds half." % g["dir"])
    out += ["", "What to do:",
            "  · put it into the home: %s/ (its %s carries the layout — follow it, do not invent your own);" % (home, g["passport"]),
            "  · if the subject is REALLY another and it has no home — unpin («сними пин») and say why aloud;",
            "  · tool state folders under %s/ (graphs, locks, agent-state, rm, work-log) are not knowledge and are not "
            "meant by this refusal." % g["dir"]]
    return "\n".join(out)


def pre(cfg: dict, data: dict) -> None:
    """PreToolUse: refuse a write into the guard folder outside the pinned home; print hook JSON (deny or reminder)."""
    g = settings(cfg)
    if not g:
        return
    sid = str(data.get("session_id") or "")
    home = pin_of(sid)
    if not home:
        return
    root = _root(cfg, str(data.get("cwd") or ""))
    tool = str(data.get("tool_name") or "")
    ti = data.get("tool_input") if isinstance(data.get("tool_input"), dict) else {}
    targets: List[str] = []
    if tool in ("Edit", "Write", "NotebookEdit", "MultiEdit"):
        fp = ti.get("file_path") or ti.get("notebook_path") or ti.get("path")
        if isinstance(fp, str) and fp:
            targets = [fp]
    elif tool == "Bash":
        cmd = ti.get("command") if isinstance(ti.get("command"), str) else ""
        if not cmd or not WRITE_RE.search(cmd):
            return
        targets = _bash_targets(cmd, root, g["dir"])
    else:
        return
    if not targets:
        return
    rel_targets = []
    for t in targets:
        if os.path.isabs(t):
            if t == root or t.startswith(root.rstrip("/") + "/"):
                t = t[len(root.rstrip("/")) + 1:] if t != root else ""
            else:
                continue
        rel_targets.append(t)
    violation, kind, reminder = check_write(g, root, home, rel_targets, sid, cfg)
    if violation:
        _deny(violation_text(g, home, violation, kind))
    elif reminder:
        _emit("PreToolUse", reminder)


def handle_pre(data: dict) -> None:
    """Entry of `aia hook home-guard` (PreToolUse): never raises out of the hook."""
    try:
        pre(config.load(data.get("cwd") or None), data)
    except Exception:  # a guard must never break the session
        pass
