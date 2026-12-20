"""Prepare a provider's own Claude Code config dir (`<provider>/claude/`) for a fresh account.

Run: python3 provider_dir.py <claude_dir>   (main dirs: $HOME/.claude, $HOME/.claude.json — or AIA_MAIN_CLAUDE_DIR /
AIA_MAIN_CLAUDE_JSON in tests).

The dir never inherits anything that identifies the person's other account:
  * shared pieces of the main `~/.claude` are symlinked (never copied): CLAUDE.md, plugins, agents, commands, skills,
    agent-memory, flow, providers, statusline-command.sh, report-profiles;
  * `settings.json` is a sanitized copy of the main one: credentials, tokens, provider env (`ANTHROPIC_*`), proxies and
    TZ are removed, the rest (hooks, permissions, plugins, model, ...) stays; an existing edited file is left alone, an
    untouched generated copy follows the main file, a symlink to the main file is replaced by the copy;
  * `.claude.json` is seeded fresh when absent: onboarding done and trusted project entries (only
    `hasTrustDialogAccepted` and `hasClaudeMdExternalIncludesApproved`) — no userID, machineID, oauthAccount, caches or
    statistics, so Claude Code generates new ones for this dir.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys

SHARED = ("CLAUDE.md", "plugins", "agents", "commands", "skills", "agent-memory", "flow", "providers",
          "statusline-command.sh", "report-profiles")
TOP_SECRET = ("apiKeyHelper", "awsAuthRefresh", "awsCredentialExport", "gcpAuthRefresh", "otelHeadersHelper")
_ENV_SECRET = re.compile(r"(^|_)(TOKEN|TOKENS|SECRET|PASSWORD|PASSWD|API_?KEY|AUTH|AUTHORIZATION|OAUTH|COOKIE|"
                         r"CREDENTIALS?|HEADERS)(_|$)", re.I)
_PROXY_NAMES = ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "NO_PROXY", "TZ", "CLAUDE_CONFIG_DIR")


def sanitize_settings(data: dict) -> dict:
    """A copy of the main settings without anything of the old account/provider: top-level credential helpers and
    sensitive env names (tokens, keys, auth, OAuth, cookies, headers), `ANTHROPIC_*`, proxies and TZ."""
    out = json.loads(json.dumps(data)) if isinstance(data, dict) else {}
    for k in TOP_SECRET:
        out.pop(k, None)
    env = out.get("env")
    if isinstance(env, dict):
        clean = {k: v for k, v in env.items() if not _strip_env(str(k))}
        if clean:
            out["env"] = clean
        else:
            out.pop("env", None)
    return out


def _strip_env(name: str) -> bool:
    up = name.upper()
    return (up.startswith("ANTHROPIC_") or up in _PROXY_NAMES or up.endswith("_PROXY")
            or bool(_ENV_SECRET.search(name)))


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _atomic_write(path: str, text: str, mode: int = 0o600) -> None:
    tmp = "%s.tmp.%d" % (path, os.getpid())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def prepare_settings(claude_dir: str, main_claude: str) -> None:
    main = os.path.join(main_claude, "settings.json")
    try:
        with open(main, encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        return
    text = json.dumps(sanitize_settings(raw), indent=2, ensure_ascii=False) + "\n"
    target = os.path.join(claude_dir, "settings.json")
    sidecar = os.path.join(claude_dir, ".aia-settings.sha256")
    want = _sha(text)
    if os.path.islink(target):
        try:
            if os.path.realpath(target) != os.path.realpath(main):
                return
            os.unlink(target)
        except OSError:
            return
    if os.path.exists(target):
        if not os.path.isfile(target):
            return
        try:
            with open(target, encoding="utf-8") as f:
                cur = f.read()
            with open(sidecar, encoding="utf-8") as f:
                prev = f.read().strip()
        except OSError:
            return  # a file of the person: never touched
        if _sha(cur) != prev or _sha(cur) == want:
            return  # edited, or our copy is already current
    try:
        _atomic_write(target, text, 0o600)
        _atomic_write(sidecar, want + "\n", 0o600)
    except OSError:
        pass


def seed_claude_json(claude_dir: str, main_json: str) -> None:
    out = os.path.join(claude_dir, ".claude.json")
    if os.path.exists(out) or os.path.islink(out):
        return
    data = {"hasCompletedOnboarding": True, "lastOnboardingVersion": "2.1.329"}
    projects = {}
    try:
        with open(main_json, encoding="utf-8") as f:
            main = json.load(f)
        for cwd, p in (main.get("projects") or {}).items():
            if not isinstance(p, dict) or not p.get("hasTrustDialogAccepted"):
                continue
            entry = {"hasTrustDialogAccepted": True}
            if "hasClaudeMdExternalIncludesApproved" in p:
                entry["hasClaudeMdExternalIncludesApproved"] = p["hasClaudeMdExternalIncludesApproved"]
            projects[cwd] = entry
    except (OSError, ValueError, AttributeError):
        pass
    data["projects"] = projects
    try:
        _atomic_write(out, json.dumps(data, ensure_ascii=False), 0o600)
    except OSError:
        pass


def main_claude_dir() -> str:
    return os.environ.get("AIA_MAIN_CLAUDE_DIR") or os.path.expanduser("~/.claude")


def main_claude_json() -> str:
    return os.environ.get("AIA_MAIN_CLAUDE_JSON") or os.path.expanduser("~/.claude.json")


def prepare(claude_dir: str, main_claude: str = "", main_json: str = "") -> None:
    """Prepare `claude_dir` idempotently: shared symlinks, sanitized settings, fresh `.claude.json`."""
    main_claude = main_claude or main_claude_dir()
    main_json = main_json or main_claude_json()
    try:
        os.makedirs(claude_dir, mode=0o700, exist_ok=True)
        os.chmod(claude_dir, 0o700)
    except OSError:
        return
    for name in SHARED:
        src = os.path.join(main_claude, name)
        dst = os.path.join(claude_dir, name)
        try:
            if os.path.exists(src) and not os.path.exists(dst) and not os.path.islink(dst):
                os.symlink(src, dst)
        except OSError:
            pass
    prepare_settings(claude_dir, main_claude)
    seed_claude_json(claude_dir, main_json)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    prepare(sys.argv[1])
