"""A fresh environment for a session that is started again (restart spec: "The session comes back with a fresh
environment").

A pane's shell has lived for days; whatever leaked into it (a stale variable of some tool, and Claude Code's own
`CLAUDE_CODE_*` markers — with `CLAUDE_CODE_CHILD_SESSION` set the new session keeps no transcript) would be inherited
by a session typed into it. The base is the user service manager's environment (`systemctl --user show-environment`:
what a window opened from the desktop menu gets); the terminal's own variables are taken from the pane; Claude Code's
markers are always dropped.
"""

from __future__ import annotations

import fnmatch
import os
import shlex
import subprocess
from typing import Dict, Iterable, List, Optional

# from the session's own process: the terminal it lives in, and PATH — the manager's PATH often lacks the user's tool
# managers (mise, nvm, ~/.local/bin), and `claude` itself is a script that needs them (live 2026-11-28)
PANE_KEYS = ["PATH", "TERM", "COLORTERM", "TERM_PROGRAM", "TERM_PROGRAM_VERSION", "TMUX", "TMUX_PANE",
             "SSH_AUTH_SOCK", "SSH_CONNECTION", "SSH_TTY"]
# never passed on: Claude Code's markers of "a session runs here" (inherited, they break the new session)
DROP = ["CLAUDECODE", "CLAUDE_CODE_*", "CLAUDE_PID", "CLAUDE_EFFORT", "CLAUDE_PROJECT_DIR", "AIA_INNER", "AIA_IDENTITY"]
# a setting, not a marker: `build` keeps the window of the model when the shell the session comes back in has it (a
# container's pane shell does); a launcher that sets it for itself overrides it, a plain claude gets it dropped (without_provider)
KEEP = ["CLAUDE_CODE_MAX_CONTEXT_TOKENS"]


# the tab's own block of `/background` (launch.no_bg_prefix): a `*_DISABLE_*` setting that every other process aia starts
# must NOT inherit — `claude --bg` and `claude agents --json` stop working with it
NO_BG = "CLAUDE_CODE_DISABLE_AGENT_VIEW"


def manager_env() -> Dict[str, str]:
    """The user service manager's environment, {} where there is none (macOS, containers)."""
    try:
        p = subprocess.run([os.environ.get("AIA_SYSTEMCTL") or "systemctl", "--user", "show-environment"],
                           capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return {}
    if p.returncode != 0:
        return {}
    return dict(l.split("=", 1) for l in p.stdout.splitlines() if "=" in l)


def _dropped(key: str, patterns: Iterable[str]) -> bool:
    return any(fnmatch.fnmatchcase(key, p) for p in patterns)


def build(cfg: dict, pane_env: Dict[str, str], fallback: Dict[str, str]) -> Dict[str, str]:
    """Base (manager, or `fallback` when there is no manager) + the pane's terminal keys, minus DROP and
    `restart.env_drop`."""
    r = cfg.get("restart", {})
    base = manager_env()
    if not base.get("PATH") or not base.get("HOME"):
        base = dict(fallback)
    for k in PANE_KEYS + list(r.get("env_from_pane") or []):
        if k in pane_env:
            base[k] = pane_env[k]
    drop = DROP + list(r.get("env_drop") or [])
    out = {k: v for k, v in base.items() if k in KEEP or not _dropped(k, drop)}
    if out.get("PATH"):
        out["PATH"] = clean_path(out["PATH"])
    return out


def _configured_drop() -> List[str]:
    from . import config
    try:
        return list((config.load().get("restart") or {}).get("env_drop") or [])
    except Exception:  # the environment of a child is never worth a crash
        return []


def without_markers(env: Dict[str, str], extra: Optional[Iterable[str]] = None) -> Dict[str, str]:
    """`env` without Claude Code's markers of "a session runs here" (its `*_DISABLE_*` settings stay), without `extra`
    patterns (`restart.env_drop`), with PATH cleaned of plugin bin dirs. For every process aia starts from inside a
    session that is not that session: a multiplexer server created now keeps the environment for all its tabs (live
    2026-11-28: a tmux session created by `aia tab open` gave every claude in it "Transcript saving is off — inherited
    CLAUDE_CODE_CHILD_SESSION marker")."""
    drop = DROP + list(_configured_drop() if extra is None else extra)
    out = {k: v for k, v in env.items() if k != NO_BG and (("_DISABLE_" in k and k.startswith("CLAUDE_CODE_")) or not _dropped(k, drop))}
    if out.get("PATH"):
        out["PATH"] = clean_path(out["PATH"])
    return out


def without_provider(env: Dict[str, str]) -> Dict[str, str]:
    """`env` of a session that comes back as plain claude: the provider variables of whoever starts it (a restart run
    from a session on another provider) are not its own. A launcher (a wrapper) sets its own — left to it."""
    provider = bool(env.get("ANTHROPIC_BASE_URL"))  # a base URL makes the ANTHROPIC_* set a provider's; else it is the user's key
    return {k: v for k, v in env.items() if not (provider and k.startswith("ANTHROPIC_"))
            and k != "CLAUDE_CODE_MAX_CONTEXT_TOKENS"}


def plugin_dirs() -> List[str]:
    """Where Claude Code keeps plugins: their bin dirs in PATH are added by Claude Code itself on start."""
    homes = [os.path.expanduser("~/.claude")] + ([os.environ["CLAUDE_CONFIG_DIR"]]
                                                if os.environ.get("CLAUDE_CONFIG_DIR") else [])
    return [os.path.join(os.path.abspath(h), "plugins") + os.sep for h in homes]


def clean_path(path: str) -> str:
    """PATH without the old session's plugin bin dirs (a stale version would shadow the updated one) and repeats."""
    seen, out = set(), []
    for d in path.split(os.pathsep):
        if not d or d in seen or any(os.path.abspath(d).startswith(p) for p in plugin_dirs()):
            continue
        seen.add(d)
        out.append(d)
    return os.pathsep.join(out)


def script(env: Dict[str, str], shell: str, command: str) -> str:
    """A one-shot sh script: replace the pane's shell with a fresh interactive one running `command`, which stays
    open after it (`exec <shell>`), so the pane keeps a shell with the fresh environment. The script removes itself."""
    shell = shell or "bash"
    pairs = " ".join(shlex.quote("%s=%s" % kv) for kv in sorted(env.items()))
    inner = "%s; exec %s" % (command, shlex.quote(shell))
    return "#!/bin/sh\nrm -f \"$0\"\nexec env -i %s %s -ic %s\n" % (pairs, shlex.quote(shell), shlex.quote(inner))


def shell_of(env: Dict[str, str], parent_argv: List[str]) -> str:
    """The shell to come back in: the pane's own (parent of claude) if it is a known shell, else $SHELL, else bash."""
    from .restart import SHELLS
    for a in parent_argv[:1]:
        b = os.path.basename(a).lstrip("-")
        if b in SHELLS:
            return b
    s = os.path.basename(env.get("SHELL") or "")
    return s if s in SHELLS else "bash"
