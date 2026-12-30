"""harness — the adapter table: one class per harness, one registry, one place deciding who runs a name.

`Harness` is the base: every operation defaults to "unsupported" (a clear `Result` or an empty value, never an
AttributeError), a subclass overrides what its harness can do and lists it in `caps`. Callers ask `h.caps` /
`h.supports(cap)` instead of `if harness in ("codex", "opencode")`. The subclasses delegate to the adapter modules
(`mcode`, `codex`, `opencode`, `claude`): the logic is not here yet, the table is.

`of(cfg, name)` is the ONLY place that decides precedence for a named session: the live process first (a live Claude row,
then a live tmux window of mcode, codex, opencode, then a live pi supervisor), then the wake-list role (mcode, codex, opencode, pi); a name nobody
knows is Claude's (recipes). Claude wins ties: a live Claude row beats a wake-list role of the same name, and a
Claude recipe never shadows a wake-list role that is not live as Claude. `find` is the same without the Claude default.

Capabilities (`caps`): settings (per-session settings store), idle (idle compaction rows), hooks (the harness's own
hooks installed), stats (context/usage read from its transcripts), archive (transcript archive), then (`--then` on
restart), api-sleep (sleep falls back to the HTTP API), sleep (the night `/sleep`), compact (self-compact typed or sent
by the engine; without it the engine prints manual lines). How to add one — `docs/adding-a-harness.md`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple

from . import claude, wakelist


@dataclass(frozen=True)
class Result:
    ok: bool
    text: str = ""
    supported: bool = True

    def __bool__(self) -> bool:
        return self.ok


def unsupported(harness: str, op: str) -> Result:
    return Result(False, "%s: '%s' is not supported by this harness" % (harness, op), supported=False)


class Harness:
    """Base: nothing is supported. Subclasses set `name`, `caps` and override the operations they have."""
    name = ""
    caps: frozenset = frozenset()

    def supports(self, cap: str) -> bool:
        return cap in self.caps

    # identity and registry
    def roles(self, cfg: Optional[dict] = None) -> dict:
        return {}

    def role(self, cfg: Optional[dict], name: str) -> Optional[dict]:
        return self.roles(cfg).get(name)

    def session_id(self, cfg: Optional[dict], name: str) -> Optional[str]:
        return None

    def role_of_session(self, cfg: Optional[dict], sid: str) -> str:
        return ""

    def calling_role(self, cfg: Optional[dict] = None) -> str:
        return ""

    # process
    def launch_argv(self, cfg: Optional[dict], name: str, model: str = "", extra=()) -> list:
        return []

    def windows(self, cfg: dict, name: str) -> List[dict]:
        return []

    def open_tab(self, cfg: dict, name: str, argv: List[str], wd: str) -> Tuple[Optional[str], str]:
        return unsupported(self.name, "open_tab").text, ""

    def wait_live(self, cfg: dict, name: str, timeout: float) -> Optional[str]:
        return unsupported(self.name, "wait_live").text

    def status(self, cfg: Optional[dict], name: str) -> Tuple[str, str]:
        return "unknown", "%s: status is not supported by this harness" % self.name

    def session_info(self, cfg: Optional[dict], name: str) -> dict:
        return {}

    # actions the engine does not (yet) do through the table
    def compact(self, cfg: dict, role: str, focus: str, wake: bool = True) -> Result:
        return unsupported(self.name, "compact")

    def nudge(self, cfg: dict, role: str, text: str) -> Result:
        return unsupported(self.name, "nudge")

    def sleep_relaunch(self, cfg: dict, role: str, sid: str) -> Result:
        return unsupported(self.name, "sleep_relaunch")

    # --- E2b: settings store, idle rows/usage/force, sleep roles/act, stats rows (callers iterate REGISTRY / ask caps)
    settings_label = ""        # "Codex" in `/session-config` lines
    idle_cache = False         # idle: the answer carries a prompt-cache kind (the cache-window trigger); False — % of window
    sleep_dry = ""             # what a dry run says a closed role's wake would do

    def settings_of(self, name: str) -> dict:
        """A copy of the role's settings object ({} when the harness keeps none)."""
        return {}

    def settings_set(self, name: str, items: dict) -> None:
        raise KeyError(name)

    def settings_path(self, name: str) -> str:
        return ""

    def current(self, cfg: dict, role: str) -> dict:
        """{"window", "model", "window_why"} of the role's live session (the harness's own state)."""
        return {"window": None, "model": "?", "window_why": ""}

    def idle_rows(self, cfg: dict) -> list:
        return []

    def idle_usage(self, cfg: dict, sid: str, pid=None, row: Optional[dict] = None) -> Optional[dict]:
        return None

    def idle_force(self, cfg: dict, row: dict, log, action: str = "compact") -> bool:
        return False

    def stats_rows(self, cfg: dict, since: float, show_all: bool, bridge: Optional[str], seen: set) -> list:
        return []

    def sleep_roles(self, cfg: dict, exclude: set) -> list:
        """The roles with a persistent home that tonight's `/sleep` may reach (`sleep.roles` row dicts), minus the
        names in `exclude` (owned by a harness later in the registry)."""
        return []

    def sleep_act(self, cfg: dict, r: dict, dry: bool, log) -> tuple:
        """(True/False/None, what): acted / failed / skipped."""
        return None, "%s: sleep is not supported by this harness" % self.name

    def sleep_state(self, cfg: dict, r: dict) -> str:
        return ""


    # --- E2a: up / close of a role (sessions.open_role / close_role run them; Claude's own path stays in tab / sessions)
    article_name = ""          # "an mcode", "a codex": the wording of the refusals about its roles
    cwd_flag = "--cwd"         # the wake-list flag that names the role's directory (for the message)

    def up(self, cfg, name, entry=None, prov=None, model=None, dry=False, extra=None) -> int:
        import sys
        print("aia: %s" % unsupported(self.name, "up").text, file=sys.stderr)
        return 1

    def close(self, cfg, name, yes=True, force=False) -> int:
        import sys
        print("aia: %s" % unsupported(self.name, "close").text, file=sys.stderr)
        return 1

    def up_prepare(self, cfg, name, entry, model, extra, dry, wd):
        """The harness's own part of `aia up`: (argv, the dry-run line, what the `tab` line says), or an exit code."""
        return 1


    # --- E3: reaching a live session — its window, a prompt API, typing into its pane, `aia restart self`
    locates_by_window = False  # the pane address comes from the role's tmux window (not from the process environment)

    def window_addr(self, cfg: dict, row: dict) -> Optional[dict]:
        """Pane address of the role's window (only where `locates_by_window`), or None."""
        return None

    def prompt(self, cfg: dict, row: dict, text: str) -> Optional[str]:
        """Deliver `text` through the harness's own API: "api" accepted, "" refused, None — it has none (use the pane)."""
        return None

    def pane_free(self, adapter, addr: dict, cc: dict, log) -> bool:
        from . import terminal
        return terminal.input_free(adapter, addr, cc["busy_tries"], cc["busy_pause"], log)

    def pane_put(self, cfg: dict, adapter, addr: dict, line: str, command: bool = False) -> bool:
        from . import terminal
        return terminal.type_line(adapter, addr, line)

    def self_request(self, cfg: dict, role: str, sid: str, argv: list) -> int:
        """`aia restart self` called from a role of this harness (Claude's own path stays in restart)."""
        return 1


class Claude(Harness):
    name = "claude"
    caps = frozenset({"settings", "idle", "hooks", "stats", "archive", "sleep", "compact"})

    def roles(self, cfg=None):
        return {e.name: {"args": e.args, "relaunch": e.relaunch}
                for e in wakelist.entries(cfg) if e.adapter == "claude"}

    def windows(self, cfg, name):
        return list(claude.by_name(name))

    def status(self, cfg, name):
        rows = claude.by_name(name)
        if not rows:
            return "unknown", "claude: no live session named %s" % name
        row = rows[0]
        return ("idle", "idle") if claude.is_idle(row) else ("busy", claude.busy_why(row))

    # --- E2b: Claude's side (the code stays in the modules it came from)
    settings_label = "Claude"
    idle_cache = True

    def settings_of(self, name):
        from . import session_settings
        return session_settings.of(name)

    def settings_set(self, name, items):
        from . import session_settings
        session_settings.set_values(name, items)

    def idle_rows(self, cfg):
        return [r for r in claude.live() if r.get("name") and r.get("sessionId")]

    def idle_usage(self, cfg, sid, pid=None, row=None):
        from . import effective
        path = claude.transcript(sid)
        if not path:
            return None
        u = claude.last_usage(path)
        if not u["tokens"]:
            return None
        win, src = effective.window(cfg, sid, pid, u["tokens"], u["model"])
        return dict(u, window=win, window_source=src, pct=u["tokens"] * 100 // win, exp=u["ts"] + u["ttl"])

    def idle_force(self, cfg, row, log, action="compact"):
        from . import idle
        return idle._force_claude(cfg, row, log, action)

    def stats_rows(self, cfg, since, show_all, bridge, seen):
        from . import stats
        return stats._claude_rows(cfg, since, show_all, bridge, seen)

    def sleep_roles(self, cfg, exclude):
        from . import sleep
        return sleep._claude_roles(cfg, exclude)

    def sleep_act(self, cfg, r, dry, log):
        from . import sleep
        return sleep._act_claude(cfg, r, dry, log)

    def sleep_state(self, cfg, r):
        if r.get("superseded"):
            return "superseded → %s" % r["superseded"].get("superseded_in")
        row = r.get("live")
        return ("live, " + ("idle" if claude.is_idle(row) else claude.busy_why(row))) if row else "closed"


class _Adapter(Harness):
    """A harness whose adapter module has the standard wake-list/session-map/tmux functions."""
    module_name = ""

    @property
    def mod(self):
        from importlib import import_module
        return import_module("aia." + self.module_name)

    def roles(self, cfg=None):
        return self.mod.roles(cfg)

    def role(self, cfg, name):
        return self.mod.role(cfg, name)

    def session_id(self, cfg, name):
        return self.mod.session_id(name)

    def role_of_session(self, cfg, sid):
        return self.mod.role_of_session(sid)

    def calling_role(self, cfg=None):
        return self.mod.calling_role(cfg)

    def windows(self, cfg, name):
        return self.mod.windows(cfg, name)

    def open_tab(self, cfg, name, argv, wd):
        return self.mod.open_tab(cfg, name, argv, wd)

    def wait_live(self, cfg, name, timeout):
        return self.mod.wait_live(cfg, name, timeout)

    # --- E2b: the standard adapter side — settings store, idle rows, sleep roles/act/nudge, written once
    def settings_of(self, name):
        from . import session_settings
        return session_settings.store_of(self.name, name) if self.supports("settings") else {}

    def settings_set(self, name, items):
        from . import session_settings
        if not self.supports("settings"):
            raise KeyError(name)
        session_settings.store_set_values(self.name, name, items)

    def settings_path(self, name):
        from . import session_settings
        return session_settings.store_path(self.name, name) if self.supports("settings") else ""

    def idle_rows(self, cfg):
        """Live roles of this harness as idle rows."""
        out = []
        for name in sorted(self.roles(cfg)):
            sid = self.session_id(cfg, name)
            if not sid:
                continue
            wins = self.windows(cfg, name)
            if not wins:
                continue
            st, _ = self.status(cfg, name)
            out.append({"name": name, "sessionId": sid, "agent": name, "pid": wins[0].get("pid"),
                        "kind": self.name, "status": st if st in ("idle", "busy") else "unknown",
                        "harness": self.name})
        return out

    sleep_home_arg = False     # a role may name its home with `--home <dir>` in its wake-list entry (mcode)

    def sleep_roles(self, cfg, exclude):
        import os
        from . import home, sleep
        wake = sleep._wake_entries(cfg)
        out = []
        for name, entry in sorted(self.roles(cfg).items()):
            if name in exclude:
                continue
            sid = self.session_id(cfg, name) or ""
            home_path = home.home_of(cfg, sid) if sid else None
            if not home_path and self.sleep_home_arg:
                raw = sleep._arg_value(entry.get("args") or [], "--home")
                home_path = os.path.expanduser(raw) if raw else None
            if not home_path:
                continue
            out.append({"name": name, "kind": self.name, "sid": sid, "cwd": entry.get("cwd") or cfg["_root"],
                        "home": home_path, "live_" + self.name: bool(self.windows(cfg, name)), "entry": entry,
                        "wake": wake.get(name) or {}})
        return out

    def sleep_act(self, cfg, r, dry, log):
        from . import sleep
        return sleep._act_adapter(self, cfg, r, dry, log)

    def sleep_state(self, cfg, r):
        from . import sleep
        if r.get("live_" + self.name):
            return "live, " + self.status(cfg, r["name"])[0]
        return "closed" if sleep._relaunch_on(r) else "closed (relaunch off)"

    def sleep_nudge(self, cfg, role, text):
        """Put `text` into the role's ai-most inbox (the sleep nudge)."""
        from . import deliver
        if not deliver.aimost():
            return Result(False, "no ai-most bridge — nowhere to deliver")
        if deliver.inbox_put(role, text, sender="aia-sleep"):
            return Result(True, "nudge via aimost")
        return Result(False, "aimost inbox put failed")


    # --- E2a: the shared up / close (`sessions.open_role` / `close_role`); tests patch these methods on the instance
    def up(self, cfg, name, entry=None, prov=None, model=None, dry=False, extra=None) -> int:
        from . import sessions
        return sessions.open_role(cfg, self, name, entry, prov, model, dry, extra)

    def close(self, cfg, name, yes=True, force=False) -> int:
        from . import sessions
        return sessions.close_role(cfg, self, name, yes, force)


class Mcode(_Adapter):
    name = "mcode"
    module_name = "mcode"
    caps = frozenset({"sleep"})

    def launch_argv(self, cfg, name, model="", extra=()):
        return self.mod.launch_argv(cfg, name, model=model, extra=extra)

    def status(self, cfg, name):
        return self.mod.status(name)

    # --- E2b
    sleep_home_arg = True
    sleep_dry = "mcode exec"

    def sleep_relaunch(self, cfg, role, sid, log=None):
        from . import sleep
        entry = self.role(cfg, role) or {}
        ok, text = sleep._mcode_exec(cfg, {"name": role, "entry": entry, "sid": sid,
                                           "cwd": entry.get("cwd") or cfg["_root"]}, log or (lambda m: None))
        return Result(ok, text)


    # --- E2a
    article_name = "an mcode"

    def up_prepare(self, cfg, name, entry, model, extra, dry, wd):
        import shlex
        argv = self.mod.launch_argv(cfg, name, entry, model or "", extra or [])
        sid = self.mod.session_id(name)
        note = "--session " + sid if sid else "new conversation"
        return argv, "(dry) mcode %s [tmux, %s, cwd %s]" % (" ".join(shlex.quote(a) for a in argv[1:]), note, wd), note


class Codex(_Adapter):
    name = "codex"
    module_name = "codex"
    caps = frozenset({"settings", "idle", "hooks", "stats", "then", "sleep", "compact", "self_request"})

    def launch_argv(self, cfg, name, model="", extra=()):
        return self.mod.launch_argv(cfg, name, model=model, extra=extra)

    def status(self, cfg, name):
        return self.mod.status(name)

    def session_info(self, cfg, name):
        return self.mod.session_info(name)

    # --- E2b
    settings_label = "Codex"
    sleep_dry = "codex exec"

    def current(self, cfg, role):
        st = self.mod.session_info(role)
        return {"window": st.get("window"), "model": st.get("model") or "?", "window_why": "current rollout, effective"}

    def idle_usage(self, cfg, sid, pid=None, row=None):
        """A Codex role has no transcript: its last `token_count` in the session rollout gives tokens and window (the
        cache kind is not in the rollout: ttl 0 means only the percentage-of-window trigger can fire)."""
        import os
        import time
        p = self.mod.find_rollout(sid)
        if not p:
            return None
        st = self.mod.rollout_status(p)
        tok, win = st.get("tokens"), st.get("window")
        if not isinstance(tok, int) or tok <= 0 or not isinstance(win, int) or win <= 0:
            return None
        try:
            ts = int(os.path.getmtime(p))
        except OSError:
            ts = int(time.time())
        return {"tokens": tok, "window": win, "window_source": "rollout", "pct": tok * 100 // win,
                "ts": ts, "ttl": 0, "exp": 0, "model": st.get("model") or ""}

    def idle_force(self, cfg, row, log, action="compact"):
        from . import idle
        return idle._force_codex(cfg, row, log)

    def stats_rows(self, cfg, since, show_all, bridge, seen):
        from . import stats
        return stats._codex_rows(cfg, since, show_all, bridge, seen)

    def sleep_relaunch(self, cfg, role, sid, log=None):
        from . import sleep
        entry = self.role(cfg, role) or {}
        ok, text = sleep._codex_exec({"name": role, "entry": entry, "sid": sid,
                                      "cwd": entry.get("cwd") or cfg["_root"]}, log or (lambda m: None))
        return Result(ok, text)


    # --- E2a
    article_name = "a codex"
    cwd_flag = "-C"

    def up_prepare(self, cfg, name, entry, model, extra, dry, wd):
        import shlex
        argv = self.mod.launch_argv(cfg, name, entry, model or "", extra or [])
        sid = self.mod.session_id(name)
        note = "session " + sid if sid else "new conversation"
        return argv, "(dry) %s [tmux, %s, cwd %s]" % (" ".join(shlex.quote(a) for a in argv), note, wd), note

    # --- E3
    locates_by_window = True

    def window_addr(self, cfg, row):
        from . import procs
        wins = self.mod.windows(cfg, row.get("name") or "")
        if not wins or not wins[0].get("pane"):
            return None
        w = wins[0]
        addr = {"adapter": "tmux", "server": "", "session": w["tsession"], "pane": w["pane"],
                "seen": row.get("name") or ""}
        if w.get("pid"):
            addr["pid"], addr["start"] = str(w["pid"]), procs.start(w["pid"])
        return addr

    def pane_free(self, adapter, addr, cc, log):
        from . import terminal
        return terminal.input_free_codex(adapter, addr, cc["busy_tries"], cc["busy_pause"], log)

    def pane_put(self, cfg, adapter, addr, line, command=False):
        from . import terminal
        if command:
            return terminal.type_codex_command(adapter, addr, line)
        return terminal.type_codex_line(adapter, addr, line, self.mod.submit_keys(cfg))

    def self_request(self, cfg, role, sid, argv):
        """The request names the role; the Stop hook restarts its tmux window on the same mapped session and types
        the wake-up skill mention."""
        import json
        import sys
        from . import codex_hooks, restart
        if any(a not in ("--no-wake",) for a in argv):
            print(restart.__doc__)
            return 2
        codex = self.mod
        if not codex.windows(cfg, role):
            return restart._fail("no live tmux window for the Codex role %r — nothing to restart" % role, 1)
        trusted = codex_hooks.trusted()
        if trusted is False:
            return restart._fail("the engine's Codex hooks are not trusted — trust them in `/hooks` (SessionStart "
                                 "role file, Stop self-compact/checks, PostToolUse context budget, PreToolUse "
                                 "bash-lint, UserPromptSubmit reply-shape; `aia codex-hooks check`), or run `aia "
                                 "restart run %s` from outside" % role, 1)
        if trusted is None:
            print("aia restart: cannot read [hooks.state] of %s on this Python — the Stop hook may not fire"
                  % codex.config_path(), file=sys.stderr)
        then = "" if "--no-wake" in argv else codex.WAKE_SKILL
        with open(restart._self_path(sid), "w", encoding="utf-8") as f:
            json.dump({"sid": sid, "name": role, "then": then, "codex": True}, f)
        restart._log("self %s (%s): requested (codex)" % (role, sid))
        print("aia restart: request accepted — after this turn %r is restarted (same Codex session)%s. End the turn "
              "now." % (role, (", then " + then) if then else ""))
        return 0


class Opencode(_Adapter):
    name = "opencode"
    module_name = "opencode"
    caps = frozenset({"settings", "idle", "stats", "sleep", "api-sleep", "compact"})

    def launch_argv(self, cfg, name, model="", extra=()):
        return self.mod.launch_argv(cfg, name, extra=extra)

    def status(self, cfg, name):
        return self.mod.status(cfg, name)

    # --- E2b
    settings_label = "OpenCode"
    sleep_dry = "api sleep"

    def current(self, cfg, role):
        sid = self.mod.session_id(role) or ""
        u = self.mod.session_usage(cfg, sid) or {}
        w = u.get("window") or {}
        info = self.mod.session_info(cfg, sid) or {}
        m = info.get("model") or w.get("model") or {}
        model = ("%s/%s" % (m.get("providerID"), m.get("id"))) if isinstance(m, dict) and m.get("id") else "?"
        win = w.get("limit")
        return {"window": win if isinstance(win, int) and win > 0 else None, "model": model,
                "window_why": "context/usage"}

    def idle_usage(self, cfg, sid, pid=None, row=None):
        import time
        from . import session_settings
        u = self.mod.session_usage(cfg, sid)
        if not isinstance(u, dict):
            return None
        w = u.get("window") or {}
        tok, win = w.get("measured"), w.get("limit")
        if not isinstance(tok, int) or not isinstance(win, int) or tok <= 0 or win <= 0:
            return None
        rname = (row or {}).get("name") or ""
        over = session_settings.window_in(self.settings_of(rname)) or session_settings.window_in(
            session_settings.agent_layer(rname, cfg)[0])
        if isinstance(over, int) and over > 0:
            win, src = over, "session"
        else:
            src = "usage"
        info = self.mod.session_info(cfg, sid) or {}
        upd = ((info.get("time") or {}).get("updated") or 0)
        ts = int(upd / 1000) if isinstance(upd, (int, float)) and upd > 0 else int(time.time())
        m = w.get("model") or {}
        model = ("%s/%s" % (m.get("providerID"), m.get("id"))) if isinstance(m, dict) and m.get("id") else ""
        return {"tokens": tok, "window": win, "window_source": src, "pct": tok * 100 // win,
                "ts": ts, "ttl": 0, "exp": 0, "model": model}

    def idle_force(self, cfg, row, log, action="compact"):
        from . import idle
        return idle._force_opencode(cfg, row, log)

    def stats_rows(self, cfg, since, show_all, bridge, seen):
        from . import stats
        return stats._opencode_rows(cfg, since, show_all, bridge, seen)

    def sleep_nudge(self, cfg, role, text):
        """The inbox first; else the V2 prompt API with the `sleep` skill attached."""
        from . import deliver
        if deliver.aimost() and deliver.inbox_put(role, text, sender="aia-sleep"):
            return Result(True, "nudge via aimost")
        code, _ = self.mod.skill_prompt(cfg, self.mod.session_id(role) or "", "sleep", text, source="sleep")
        return Result(200 <= code < 300, "nudge via api" if 200 <= code < 300 else "nowhere to deliver")

    def sleep_relaunch(self, cfg, role, sid, log=None):
        from . import sleep
        if not self.mod.ensure_service(cfg):
            return Result(False, "V2 service did not come up")
        code, _ = self.mod.skill_prompt(cfg, sid, "sleep", sleep._say(role, "opencode"), source="sleep")
        return Result(200 <= code < 300, "woken via api" if 200 <= code < 300 else
                      "prompt API refused (HTTP %s)" % code)


    # --- E2a
    article_name = "an opencode"

    def up_prepare(self, cfg, name, entry, model, extra, dry, wd):
        """A role without a mapped session gets one created through the V2 service first (not on a dry run)."""
        import shlex
        from . import session_settings
        from .sessions import _say
        mod = self.mod
        sid = mod.session_id(name)
        want_model = model or session_settings.model_in(session_settings.opencode_of(name)) or ""
        if dry:
            argv = mod.launch_argv(cfg, name, entry, extra or [])
            return argv, "(dry) %s [tmux, opencode, cwd %s]" % (" ".join(shlex.quote(a) for a in argv), wd), ""
        if not sid:
            if not mod.ensure_service(cfg):
                _say("opencode role %r has no mapped session and the V2 service did not come up — start it (`%s service start`) "
                     "and repeat" % (name, mod.command(cfg)))
                return 1
            use_model = want_model or entry.get("model") or ""
            sid = mod.session_create(cfg, name, wd, agent=entry.get("agent") or "", model=use_model)
            if not sid:
                _say("the V2 service refused to create the session of %r (agent %r, model %r)"
                     % (name, entry.get("agent") or "", use_model))
                return 1
            mod.note_session(name, sid)
        elif want_model:
            if not mod.session_set_model(cfg, sid, want_model):
                _say("could not set model %r on the session of %r through the V2 service — starting it as it is"
                     % (want_model, name))
        return mod.launch_argv(cfg, name, entry, extra or []), "", "session %s" % sid

    # --- E3
    def prompt(self, cfg, row, text):
        st, _ = self.mod.session_prompt(cfg, row.get("sessionId") or "", text, delivery="queue")
        return "api" if 200 <= st < 300 else ""


class Pi(_Adapter):
    """pi (`pi --mode rpc`), headless: one supervisor process per role (`aia pi serve`, unit `aia-pi@<role>`) — no tmux window,
    nobody types into it. Status, usage and compaction come from the supervisor's state file and pi's session JSONL; the
    role's `windows()` is its supervisor. Not in `ADAPTERS`: the panel's table and the tmux-window precedence are for
    harnesses with a window (`SUPERVISED`)."""
    name = "pi"
    module_name = "pi"
    caps = frozenset({"stats", "compact"})
    article_name = "a pi"

    def launch_argv(self, cfg, name, model="", extra=()):
        return self.mod.launch_argv(cfg, name, extra=extra)

    def status(self, cfg, name):
        return self.mod.status(cfg, name)

    def session_info(self, cfg, name):
        return self.mod.session_info(cfg, name)

    def open_tab(self, cfg, name, argv, wd):
        return unsupported(self.name, "open_tab").text, ""

    def wait_live(self, cfg, name, timeout):
        return unsupported(self.name, "wait_live").text

    def up(self, cfg, name, entry=None, prov=None, model=None, dry=False, extra=None) -> int:
        """`aia up <role>` starts the role's supervisor unit (no window to open)."""
        import subprocess
        import sys
        unit = "aia-pi@%s.service" % name
        if dry:
            print("(dry) systemctl --user start %s" % unit)
            return 0
        r = subprocess.run(["systemctl", "--user", "start", unit])
        if r.returncode:
            print("aia: could not start %s" % unit, file=sys.stderr)
        return r.returncode

    def close(self, cfg, name, yes=True, force=False) -> int:
        import subprocess
        import sys
        unit = "aia-pi@%s.service" % name
        if not yes:
            print("%s would be stopped (systemctl --user stop %s); repeat with --yes" % (name, unit))
            return 0
        r = subprocess.run(["systemctl", "--user", "stop", unit])
        if r.returncode:
            print("aia: could not stop %s" % unit, file=sys.stderr)
        return r.returncode

    def compact(self, cfg, role, focus, wake=True):
        """A request the supervisor runs as RPC `compact` when pi is idle (waits for its answer)."""
        from . import pi_serve
        ok, text = pi_serve.request_compact(cfg, role, focus)
        return Result(ok, text)

    def stats_rows(self, cfg, since, show_all, bridge, seen):
        import os
        from . import stats
        rows = []
        for name in self.mod.roles(cfg):
            sid = self.mod.session_id(name)
            path = self.mod.session_file(name, cfg)
            if not sid or sid in seen or not path:
                continue
            live = bool(self.mod.windows(cfg, name))
            if not live and not (show_all and os.path.getmtime(path) >= since):
                continue
            seen.add(sid)
            r = self.mod.scan_session(path, since)
            info = self.mod.session_info(cfg, name)
            win = info.get("window")
            tok = info.get("tokens") if live else r["tokens"]   # live: pi's own count (None right after a compaction)
            pct = round(100 * tok / win) if tok is not None and win else None
            last = None
            if r["last"]:
                import datetime
                last = datetime.datetime.fromtimestamp(r["last"], datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
            row = {"name": name, "harness": "pi", "session_id": sid, "alive": live, "autocompact_pct": None,
                   "tiers": None, "thresholds_from": stats.FROM_NONE, "tokens": tok, "window": win,
                   "window_source": "state" if win else "none", "pct": pct, "threshold_tokens": None,
                   # pi's compaction entry does not say who asked: all are counted as auto
                   "compacts_today": {"auto": r["since"], "manual": 0}, "compacts_total": {"auto": r["compactions"], "manual": 0},
                   "last_compact": last, "warn": False}
            if bridge:
                row["mode"] = stats.mode_of(bridge, name)
            rows.append(row)
        return rows


REGISTRY = {h.name: h for h in (Claude(), Mcode(), Codex(), Opencode(), Pi())}
ADAPTERS = ("mcode", "codex", "opencode")        # the non-Claude harnesses with a tmux window, in the order ties between them break
SUPERVISED = ("pi",)                              # harnesses with no window: a supervisor process per role (after ADAPTERS in precedence)


def get(name: str) -> Harness:
    """The harness called `name` (a `Harness` that supports nothing for an unknown name)."""
    return REGISTRY.get(name) or Harness()


def live(cfg: dict, name: str) -> str:
    """The harness of the LIVE process named `name`: claude|mcode|codex|opencode|pi, "" when nothing live carries it."""
    if claude.by_name(name):
        return "claude"
    for h in ADAPTERS + SUPERVISED:
        try:
            if REGISTRY[h].windows(cfg, name):
                return h
        except Exception:
            continue
    return ""


def role(cfg: dict, name: str) -> str:
    """The non-Claude harness whose wake-list entry is `name`, "" when none (a broken list hides no other harness)."""
    for h in ADAPTERS + SUPERVISED:
        try:
            if REGISTRY[h].role(cfg, name) is not None:
                return h
        except Exception:
            continue
    return ""


def find(cfg: dict, name: str) -> str:
    """Live first, then the wake-list role, else "" (an unknown name)."""
    return live(cfg, name) or role(cfg, name)


def of(cfg: dict, name: str) -> Harness:
    """The harness running (or owning) the session `name` — the only precedence rule (see the module doc); an unknown
    name is Claude's."""
    return REGISTRY[find(cfg, name) or "claude"]
