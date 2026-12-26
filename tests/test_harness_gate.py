"""Gate: harness-specific code lives in the harness table (docs/adding-a-harness.md). A module under src/aia may call
`mcode.` / `codex.` / `opencode.` functions or compare a harness name string only if it is an adapter module itself,
the table, the wake-list / tmux-scan readers, or on the short allowlist below (every entry says why)."""
import ast
import os
import unittest

SRC = os.path.join(os.path.dirname(__file__), "..", "src", "aia")
ADAPTERS = {"mcode", "codex", "opencode", "pi"}
NAMES = ADAPTERS | {"claude"}
EXEMPT = {"harness.py", "mcode.py", "codex.py", "codex_hooks.py", "opencode.py", "pi.py", "pi_serve.py", "cli_pi.py", "wakelist.py", "tmuxscan.py"}
ALLOW = {
    # reason per module: what is left that is not a per-harness operation of the table
    "compact.py": "request/typing pipeline of /compact: the Codex and OpenCode waits (rollout event, V2 API) are its steps",
    "usage/ingest.py": "event collectors read each harness's own transcript/db format",
    "stats.py": "context and compaction rows are read from each harness's own transcript/db format",
    "limits/adapters.py": "the codex limit source reads Codex rollouts",
    "transcript.py": "archive and trim know each harness's transcript layout",
    "hooks.py": "the Codex hook payload differs from Claude's",
    "ask_guard.py": "reads Codex turn records",
    "idle.py": "the Codex and OpenCode compaction steps (rollout event, V2 API) inside Harness.idle_force",
    "home.py": "role of a session id: asks every adapter whose role owns the id",
    "cli_home.py": "calling session id: asks every adapter",
    "effective.py": "per-harness window and tiers defaults",
    "sleep.py": "wake-list `adapter` field decides the sleep relaunch command",
    "session_edit.py": "settings file path per harness",
    "procs.py": "recognises the `codex` binary in a process list",
}


def _hits(path):
    with open(path, encoding="utf-8") as f:
        tree = ast.parse(f.read())
    out = []
    for n in ast.walk(tree):
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name)
                and n.func.value.id in ADAPTERS):
            out.append((n.lineno, "%s.%s()" % (n.func.value.id, n.func.attr)))
        if isinstance(n, ast.Compare) and any(isinstance(o, (ast.Eq, ast.NotEq, ast.In, ast.NotIn)) for o in n.ops):
            for part in [n.left] + list(n.comparators):
                consts = part.elts if isinstance(part, (ast.Tuple, ast.List, ast.Set)) else [part]
                if any(isinstance(c, ast.Constant) and c.value in ADAPTERS for c in consts):
                    out.append((n.lineno, "harness name compared"))
    return out


def _files():
    """Every module of the engine, packages included, as a path relative to src/aia (`usage/ingest.py`)."""
    out = []
    for root, _dirs, files in os.walk(SRC):
        for f in files:
            if f.endswith(".py"):
                out.append(os.path.relpath(os.path.join(root, f), SRC))
    return sorted(out)


class HarnessGate(unittest.TestCase):
    def test_no_harness_specific_code_outside_the_table(self):
        bad = []
        for fn in _files():
            if fn in EXEMPT or fn in ALLOW:
                continue
            bad += ["%s:%d %s" % (fn, ln, what) for ln, what in _hits(os.path.join(SRC, fn))]
        self.assertEqual(bad, [], "harness-specific code outside harness.py — add a Harness method "
                                  "(docs/adding-a-harness.md), or an ALLOW entry with its reason")

    def test_the_allowlist_has_no_dead_entries(self):
        dead = [fn for fn in ALLOW if not _hits(os.path.join(SRC, fn))]
        self.assertEqual(dead, [], "allowlist entries with nothing left to allow — delete them")


if __name__ == "__main__":
    unittest.main()
