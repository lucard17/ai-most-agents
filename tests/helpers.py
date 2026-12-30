"""Test isolation and fakes: every test gets its own state, config, transcripts and /proc, and fake `claude`
and `tmux` binaries driven by a JSON world file. Fakes append every call to <tmp>/calls (one JSON array per line)."""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import textwrap
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

FAKE = textwrap.dedent('''\
    #!/usr/bin/env python3
    """Fake %(tool)s: answers from the world file, records calls."""
    import json, os, sys
    T = os.environ["AIA_TEST_DIR"]
    args = sys.argv[1:]
    with open(os.path.join(T, "calls"), "a") as f:
        f.write(json.dumps(["%(tool)s"] + args) + "\\n")
    with open(os.path.join(T, "envs"), "a") as f:  # the markers a fake was started with
        f.write(json.dumps(["%(tool)s", sorted(k for k in os.environ if k.startswith(("CLAUDE", "PLAN_")))]) + "\\n")
    with open(os.path.join(T, "env_values"), "a") as f:  # selected values for assertions that need them
        f.write(json.dumps(["%(tool)s", {k: os.environ.get(k) for k in ("CLAUDE_CONFIG_DIR", "HTTPS_PROXY", "TZ", "AIA_EPHEMERAL", "CLAUDE_CODE_DISABLE_AGENT_VIEW")}]) + "\\n")
    world_path = os.path.join(T, "world.json")
    world = json.load(open(world_path)) if os.path.exists(world_path) else {}
    def save():
        json.dump(world, open(world_path, "w"))
    exec(open(os.path.join(T, "fake_%(tool)s.py")).read())
''')

FAKE_CLAUDE = textwrap.dedent('''\
    rows = world.setdefault("agents", [])
    if args[:2] == ["agents", "--json"]:
        print(json.dumps(rows)); sys.exit(0)
    if args[:1] == ["stop"]:
        world["agents"] = [r for r in rows if r.get("id") != args[1] and r.get("sessionId") != args[1]]
        save(); sys.exit(0)
    if "--bg" in args and "--resume" in args:
        world["bg_env"] = {k: os.environ.get(k) for k in ("CLAUDE_CODE_CHILD_SESSION", "PLAN_DB", "HOME", "MARK", "PATH")}
        if world.get("resume_fail"):
            sys.exit(1)
        old = args[args.index("--resume") + 1]
        name = args[args.index("-n") + 1] if "-n" in args else ""
        n = world.get("next_id", 0) + 1; world["next_id"] = n
        new = "%08x-0000-0000-0000-%012x" % (n, n)
        rows.append({"id": new[:8], "sessionId": new, "name": name, "kind": "background",
                     "status": "idle", "state": "done", "cwd": os.getcwd()})
        if args[-1].startswith("/compact") and world.get("compact_writes_boundary", True):
            pdir = os.path.join(T, "projects", "p"); os.makedirs(pdir, exist_ok=True)
            src = os.path.join(pdir, old + ".jsonl"); dst = os.path.join(pdir, new + ".jsonl")
            data = open(src).read() if os.path.exists(src) else ""
            open(dst, "w").write(data + json.dumps({"type": "system", "subtype": "compact_boundary"}) + "\\n")
        save(); sys.exit(0)
    if "--bg" in args and "--resume" not in args:
        if world.get("resume_fail"):
            sys.exit(1)
        name = args[args.index("-n") + 1] if "-n" in args else ""
        n = world.get("next_id", 0) + 1; world["next_id"] = n
        new = "%08x-0000-0000-0000-%012x" % (n, n)
        rows.append({"id": new[:8], "sessionId": new, "name": name, "kind": "background",
                     "status": "idle", "state": "done", "cwd": os.getcwd()})
        save(); sys.exit(0)
    sys.exit(0)
''')

FAKE_TMUX = textwrap.dedent('''\
    t = world.setdefault("tmux", {})
    if args[:2] == ["-L", args[1] if len(args) > 1 else ""]:
        args = args[2:]
    elif args[:1] == ["-S"]:  # a server by socket path; ".../default" is the default server
        if os.path.basename(args[1]) != "default":
            t = world.setdefault("tmux@" + args[1], {})
        args = args[2:]
    def target():
        return args[args.index("-t") + 1]
    def find_pane(pid):
        for sn, s in t.items():
            for p in s.get("panes", []):
                if p["id"] == pid:
                    return sn, s, p
        return None, None, None
    if args[:1] == ["list-sessions"]:
        for n in t: print(n)
        sys.exit(0)
    if args[:1] == ["list-panes"]:
        sn = target().lstrip("=").rstrip(":")
        if sn not in t: sys.exit(1)
        for p in t[sn].get("panes", []):
            print("\\t".join([p["id"], p.get("window", ""), p.get("title", "")]))
        sys.exit(0)
    if args[:1] == ["capture-pane"]:
        sn, s, p = find_pane(target())
        if not p: sys.exit(1)
        print(p.get("screen_styled" if "-e" in args else "screen", p.get("screen", ""))); sys.exit(0)
    if args[:1] == ["send-keys"]:
        sn, s, p = find_pane(target())
        if not p: sys.exit(1)
        key = "<ENTER>" if args[-1] == "Enter" and "-l" not in args else args[-1]
        if key == "<ENTER>":
            p.setdefault("keys", []).append("submit" if args[-2:] == ["C-x", "Enter"] else "enter")
        p.setdefault("typed", []).append(key); save(); sys.exit(0)
    if args[:1] == ["display-message"]:
        sn, s, p = find_pane(target())
        print(sn or ""); sys.exit(0 if sn else 1)
    if args[:1] == ["list-windows"]:
        sn = target().lstrip("=").rstrip(":")
        for w in t.get(sn, {}).get("windows", []): print(w)
        sys.exit(0)
    if args[:1] == ["new-session"]:
        t.setdefault(args[args.index("-s") + 1], {"panes": [], "windows": []}); save(); sys.exit(0)
    if args[:1] == ["new-window"]:
        sn = target().lstrip("=").rstrip(":")
        t[sn].setdefault("windows", []).append(args[args.index("-n") + 1])
        t[sn].setdefault("commands", []).append(args[args.index("-c") + 2:])
        save(); sys.exit(0)
    sys.exit(0)
''')

FAKE_SYSTEMCTL = textwrap.dedent('''\
    # `systemctl --user show-environment`: world["manager_env"], or no manager at all
    env = world.get("manager_env")
    if args[:2] != ["--user", "show-environment"] or env is None:
        sys.exit(1)
    for k, v in env.items(): print("%s=%s" % (k, v))
    sys.exit(0)
''')

SCREEN_EMPTY = "some output\n" + "─" * 40 + "\n❯ \n" + "─" * 40 + "\n  ? for shortcuts"
SCREEN_BUSY = "some output\n" + "─" * 40 + "\n❯ please also che\n" + "─" * 40 + "\n"
SCREEN_NOFRAME = "just a shell prompt $ "


class Isolated(unittest.TestCase):
    """Temp dir with state, config, projects and /proc; fakes on the env; world helpers."""

    ENV_KEYS = ("AIA_STATE_DIR", "AIA_CONFIG_HOME", "AIA_PROJECTS", "AIA_PROC", "AIA_CLAUDE",
                "AIA_TMUX", "AIA_TEST_DIR", "CLAUDE_PROJECT_DIR", "CLAUDE_CODE_SESSION_ID",
                "TMUX", "TMUX_PANE", "AIA_SYNC", "AIA_CLAUDE_CONFIG_DIRS", "AIA_PROVIDERS_DIR",
                "AIA_MCODE_WAKE_LIST", "AIA_MCODE_SESSIONS", "AIA_MCODE_ROOT",
                "AIA_CODEX_WAKE_LIST", "AIA_CODEX_SESSIONS", "AIA_CODEX_ROOT",
                "AIA_OPENCODE_WAKE_LIST", "AIA_OPENCODE_SESSIONS", "AIA_OPENCODE_SERVICE", "AIA_OPENCODE_DB",
                "AIA_PI_WAKE_LIST", "AIA_PI_BIN", "AIMOST_OPENCODE_BIN", "AIMOST_STATE_DIR",
                "AIA_FORCE_BG", "AIA_NOW", "AIA_CONTEXT_TIERS", "AIA_SPAWN_TRIES", "AIA_CONTEXT_WINDOW",
                "AIA_TMUX_SOCKET", "XDG_RUNTIME_DIR", "AIA_AIMOST", "AIA_DATA_DIR", "XDG_STATE_HOME",
                "AIA_SYSTEMCTL", "AIA_HOME_PIN", "AIA_EPHEMERAL", "AIA_MAIN_CLAUDE_DIR", "AIA_MAIN_CLAUDE_JSON",
                "AIMOST_ROLE",
                # the provider of the session running the tests must not decide what a return does
                "AIA_LAUNCHER", "ANTHROPIC_BASE_URL", "CLAUDE_CONFIG_DIR",
                # never the machine's own provider profiles
                "AI_DELEGATE_PROVIDERS_DIR",
                # the real window of the session running the tests (a 245K tesla slot, a 1M cloud session) would
                # otherwise change every context percentage the tests compute
                "CLAUDE_CODE_MAX_CONTEXT_TOKENS", "TESLA_CTX", "TESLA_SLOT", "ANTHROPIC_MODEL")

    def setUp(self):
        # on macOS the temp dir sits under /var, a symlink to /private/var: code under test and os.getcwd
        # report the resolved path, so every expectation must be built from the resolved one (CI 01.12)
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="aia-test-"))
        self._environ = dict(os.environ)  # tearDown puts back exactly this, whatever a test set or removed
        for k in list(os.environ):
            if k in self.ENV_KEYS or k.startswith(("CLAUDE", "AIA_", "TMUX")) \
                    or k.upper() in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"):
                os.environ.pop(k, None)
        self.project = os.path.join(self.tmp, "project")
        os.makedirs(self.project)
        for d in ("state", "config", "projects/p", "proc"):
            os.makedirs(os.path.join(self.tmp, d), exist_ok=True)
        os.environ.update({
            "AIA_TEST_DIR": self.tmp,
            "AIA_STATE_DIR": os.path.join(self.tmp, "state"),
            "AIA_DATA_DIR": os.path.join(self.tmp, "data"),
            "AIA_CONFIG_HOME": os.path.join(self.tmp, "config"),
            "AIA_PROJECTS": os.path.join(self.tmp, "projects"),
            "AIA_PROC": os.path.join(self.tmp, "proc"),
            "AIA_CLAUDE_CONFIG_DIRS": os.path.expanduser("~/.claude"),  # no provider dirs of the machine leak into tests
            "AIA_PROVIDERS_DIR": os.path.join(self.tmp, "providers-dir"),
            "AIA_MAIN_CLAUDE_DIR": os.path.join(self.tmp, "main-claude"),
            "AIA_MAIN_CLAUDE_JSON": os.path.join(self.tmp, "main-claude.json"),
            "CLAUDE_PROJECT_DIR": self.project,
            "AIA_SYNC": "1",
            "AIA_SPAWN_TRIES": "1",
            "AI_DELEGATE_PROVIDERS_DIR": os.path.join(self.tmp, "providers"),
            "AIA_AIMOST": "-",  # no real bridge in tests; a test that needs one points this at a fake
            "AIA_MCODE_WAKE_LIST": os.path.join(self.tmp, "wake.list"),
            "AIA_MCODE_SESSIONS": os.path.join(self.tmp, "mcode-sessions.json"),
            "AIA_MCODE_ROOT": os.path.join(self.tmp, "mcode-root"),
            "AIA_CODEX_WAKE_LIST": os.path.join(self.tmp, "codex-wake.list"),
            "AIA_CODEX_SESSIONS": os.path.join(self.tmp, "codex-sessions.json"),
            "AIA_CODEX_ROOT": os.path.join(self.tmp, "codex-root"),
            "AIA_OPENCODE_WAKE_LIST": os.path.join(self.tmp, "opencode-wake.list"),
            "AIA_OPENCODE_SESSIONS": os.path.join(self.tmp, "opencode-sessions.json"),
            "AIA_OPENCODE_SERVICE": os.path.join(self.tmp, "opencode-service.json"),
            "AIA_OPENCODE_DB": os.path.join(self.tmp, "opencode.db"),
            "AIA_PI_WAKE_LIST": os.path.join(self.tmp, "pi-wake.list"),
        })
        # never the machine's own ~/.claude/agents: a live role there (with its own `launch:`) changes what tests see
        self.config({"tab": {"agent_dirs": ["{project}/.claude/agents"]}}, user=True)
        for tool, body in (("claude", FAKE_CLAUDE), ("tmux", FAKE_TMUX),
                           ("systemctl", FAKE_SYSTEMCTL)):
            path = os.path.join(self.tmp, tool)
            with open(path, "w") as f:
                f.write(FAKE % {"tool": tool})
            os.chmod(path, 0o755)
            with open(os.path.join(self.tmp, "fake_%s.py" % tool), "w") as f:
                f.write(body)
            os.environ["AIA_" + tool.upper()] = path
        self.world = {}
        self.save_world()
        # fast timings for every test
        self.config({"compact": {"busy_tries": 2, "busy_pause": 0, "wake_delay": 0, "poll": 0, "delay": 0,
                                 "bg_idle_timeout": 0, "bg_compact_timeout": 0},
                     "terminal": {"chunk_pause": 0}, "tab": {"verify_timeout": 1, "block_bg": False}, "restart": {"exit_timeout": 1}},
                    user=True)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._environ)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def provider(self, name: str = "go", **over) -> dict:
        """A provider profile `<providers dir>/<name>.json` (a hand-made ceiling of its model included)."""
        data = {"apiKeyHelper": "helper " + name, "model": "m-flash",
                "env": {"ANTHROPIC_BASE_URL": "https://p.example/x", "CLAUDE_CODE_MAX_CONTEXT_TOKENS": "200000"},
                "aia": {"max_context": {"m-flash": 1000000}}}
        data.update(over)
        d = os.environ["AI_DELEGATE_PROVIDERS_DIR"]
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, name + ".json"), "w") as f:
            json.dump(data, f)
        return data

    def launcher(self, name: str) -> str:
        """An executable `<tmp>/bin/<name>` that is the fake claude (a provider launcher in a test)."""
        d = os.path.join(self.tmp, "bin")
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, name)
        shutil.copy(os.environ["AIA_CLAUDE"], path)
        return path

    # world
    def save_world(self):
        with open(os.path.join(self.tmp, "world.json"), "w") as f:
            json.dump(self.world, f)

    def load_world(self) -> dict:
        with open(os.path.join(self.tmp, "world.json")) as f:
            self.world = json.load(f)
        return self.world

    def calls(self, tool: str = "") -> list:
        try:
            with open(os.path.join(self.tmp, "calls")) as f:
                rows = [json.loads(l) for l in f if l.strip()]
        except OSError:
            return []
        return [r for r in rows if not tool or r[0] == tool]

    def envs(self, tool: str = "") -> list:
        """Per call of a fake: the Claude / PLAN_ variables of its environment."""
        try:
            with open(os.path.join(self.tmp, "envs")) as f:
                rows = [json.loads(l) for l in f if l.strip()]
        except OSError:
            return []
        return [r[1] for r in rows if not tool or r[0] == tool]

    def env_values(self, tool: str = "") -> list:
        """Per call of a fake: {name: value} for CLAUDE_CONFIG_DIR, HTTPS_PROXY, TZ (None when unset)."""
        try:
            with open(os.path.join(self.tmp, "env_values")) as f:
                rows = [json.loads(l) for l in f if l.strip()]
        except OSError:
            return []
        return [r[1] for r in rows if not tool or r[0] == tool]

    def config(self, data: dict, user: bool = False):
        path = os.path.join(self.tmp, "config", "config.json") if user else os.path.join(
            self.project, ".claude", "ai-most-agents.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        old = {}
        if os.path.exists(path):
            with open(path) as f:
                old = json.load(f)
        old = _deep(old, data)
        with open(path, "w") as f:
            json.dump(old, f)

    @staticmethod
    def read(path: str) -> str:
        with open(path, encoding="utf-8") as f:
            return f.read()

    @staticmethod
    def write(path: str, text: str) -> None:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def log(self, component: str = "compact") -> str:
        path = os.path.join(self.tmp, "state", component + ".log")
        return self.read(path) if os.path.exists(path) else ""

    def pins(self, *parts: str) -> str:
        """Where the default pins live (`{data}/pins`)."""
        return os.path.join(self.tmp, "data", "pins", *parts)

    # transcripts
    def transcript(self, sid: str, records: list) -> str:
        path = os.path.join(self.tmp, "projects", "p", sid + ".jsonl")
        with open(path, "a") as f:
            for r in records:
                f.write(json.dumps(r) + "\n")
        return path

    def named(self, sid: str, name: str) -> str:
        return self.transcript(sid, [{"type": "custom-title", "customTitle": name}])

    # /proc
    def proc(self, pid: int, ppid: int, argv: list, env: dict = None, start: str = "1000"):
        d = os.path.join(self.tmp, "proc", str(pid))
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "status"), "w") as f:
            f.write("Name:\t%s\nPPid:\t%d\n" % (os.path.basename(argv[0]), ppid))
        fields = ["S", str(ppid)] + ["0"] * 17 + [start]
        with open(os.path.join(d, "stat"), "w") as f:
            f.write("%d (%s) %s\n" % (pid, os.path.basename(argv[0]), " ".join(fields)))
        with open(os.path.join(d, "cmdline"), "wb") as f:
            f.write(b"".join(a.encode() + b"\0" for a in argv))
        with open(os.path.join(d, "environ"), "wb") as f:
            f.write(b"".join(("%s=%s" % kv).encode() + b"\0" for kv in (env or {}).items()))


def _deep(a: dict, b: dict) -> dict:
    out = dict(a)
    for k, v in b.items():
        out[k] = _deep(out.get(k) or {}, v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


SID = "11111111-2222-3333-4444-555555555555"
