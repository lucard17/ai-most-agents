"""Prepare a provider's own Claude Code config dir (`<provider>/claude/`) for a fresh account.

Run: python3 provider_dir.py <claude_dir>   (main dirs: $HOME/.claude, $HOME/.claude.json — or AIA_MAIN_CLAUDE_DIR /
AIA_MAIN_CLAUDE_JSON in tests).

The dir never inherits anything that identifies another account, and is built only from checked settings:
  * shared pieces of the main `~/.claude` are symlinked (never copied): CLAUDE.md, plugins, agents, commands, skills,
    agent-memory, flow, providers, statusline-command.sh, report-profiles;
  * `settings.json` is built from the main file through a strict allow-list of checked top-level fields (each with its
    type) and a short allow-list of safe env names; everything else is dropped and named in the log
    (`{state}/provider-dir.log`, names only) — tokens, keys, OAuth, headers, `ANTHROPIC_*`, proxies, TZ and unknown
    settings never reach the provider dir. An existing own/edited file is left alone; an untouched generated copy
    follows the main file; a corrupted generated copy is backed up (`.corrupt-<ts>`) and rebuilt; an old symlink to the
    main file is replaced by the copy; all writes are atomic (tmp + fsync + rename, mode 600);
  * `.claude.json` is seeded fresh when absent: onboarding done and trusted project entries (only
    `hasTrustDialogAccepted` and `hasClaudeMdExternalIncludesApproved`) — no userID, machineID, oauthAccount, caches or
    statistics, so Claude Code generates new ones for this dir.
The main config dir itself is never prepared (refused and logged).
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import sys

SHARED = ("CLAUDE.md", "plugins", "agents", "commands", "skills", "agent-memory", "flow", "providers",
          "statusline-command.sh", "report-profiles")
# checked top-level fields of the main settings.json -> accepted Python type (bool is not int)
TOP_TYPES = {
    "cleanupPeriodDays": int,
    "crossSessionInbound": str,
    "effortLevel": str,
    "enabledPlugins": dict,
    "env": dict,
    "extraKnownMarketplaces": dict,
    "hooks": dict,
    "idleCompaction": bool,
    "model": str,
    "modelSettings": dict,
    "permissions": dict,
    "preferredNotifChannel": str,
    "skipAutoPermissionPrompt": bool,
    "skipDangerousModePermissionPrompt": bool,
    "skipWorkflowUsageWarning": bool,
    "statusLine": dict,
    "tui": str,
}
# safe env names shared by every provider; credentials/providers/proxies are never here
ALLOWED_ENV = frozenset((
    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC",
    "CLAUDE_CODE_DISABLE_FEEDBACK_SURVEY",
    "DISABLE_AUTOUPDATER",
    "DISABLE_ERROR_REPORTING",
    "DISABLE_TELEMETRY",
    "FORCE_HYPERLINK",
    "PLAN_DB",
    "PLAN_ENV_FILE",
))
LOG_MAX = 512 * 1024


def _log(msg: str) -> None:
    try:
        root = os.environ.get("AIA_STATE_DIR") or os.path.expanduser("~/.local/state/ai-most-agents")
        os.makedirs(root, exist_ok=True)
        path = os.path.join(root, "provider-dir.log")
        try:
            if os.path.getsize(path) > LOG_MAX:
                os.replace(path, path + ".1")
        except OSError:
            pass
        with open(path, "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (datetime.datetime.now().isoformat(timespec="seconds"), msg))
    except OSError:
        pass


def _typed(value, want) -> bool:
    if want is int:
        return isinstance(value, int) and not isinstance(value, bool)
    return isinstance(value, want)


def sanitize_report(data: dict) -> tuple:
    """(clean settings, {"top": [dropped top-level], "env": [dropped env names]}) — allow-list only, types checked."""
    dropped = {"top": [], "env": []}
    if not isinstance(data, dict):
        return {}, dropped
    out = {}
    for key, value in data.items():
        want = TOP_TYPES.get(key)
        if want is None or not _typed(value, want):
            dropped["top"].append(str(key))
            continue
        out[key] = value
    env = out.get("env") if isinstance(out.get("env"), dict) else None
    if env is not None:
        clean_env = {}
        for k, v in env.items():
            if k in ALLOWED_ENV and isinstance(v, str):
                clean_env[k] = v
            else:
                dropped["env"].append(str(k))
        if clean_env:
            out["env"] = clean_env
        else:
            out.pop("env", None)
    return out, dropped


def sanitize_settings(data: dict) -> dict:
    """Only the checked fields of the main settings (allow-list + types); nothing else."""
    return sanitize_report(data)[0]


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _atomic_write(path: str, text: str, mode: int = 0o600) -> None:
    tmp = "%s.tmp.%d" % (path, os.getpid())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _valid_json(text: str) -> bool:
    try:
        json.loads(text)
        return True
    except ValueError:
        return False


def prepare_settings(claude_dir: str, main_claude: str) -> None:
    main = os.path.join(main_claude, "settings.json")
    try:
        with open(main, encoding="utf-8") as f:
            raw = json.load(f)
    except FileNotFoundError:
        return
    except (OSError, ValueError) as e:
        _log("%s: main settings unreadable (%s) — not carried" % (main, type(e).__name__))
        return
    if not isinstance(raw, dict):
        _log("%s: main settings is not an object — not carried" % main)
        return
    clean, dropped = sanitize_report(raw)
    if dropped["top"] or dropped["env"]:
        _log("%s: dropped settings keys [%s] env [%s]" % (claude_dir, ", ".join(sorted(dropped["top"])),
                                                          ", ".join(sorted(dropped["env"]))))
    text = json.dumps(clean, indent=2, ensure_ascii=False) + "\n"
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
        except OSError:
            return
        cur_hash = _sha(cur)
        if cur_hash == want:
            try:
                if open(sidecar, encoding="utf-8").read().strip() != want:
                    _atomic_write(sidecar, want + "\n", 0o600)
            except OSError:
                _atomic_write(sidecar, want + "\n", 0o600)
            return
        try:
            with open(sidecar, encoding="utf-8") as f:
                prev = f.read().strip()
        except OSError:
            prev = ""
        if not prev:
            if not _valid_json(cur):
                _log("%s: existing own settings.json is not valid JSON — left alone" % target)
            return  # an own file without our mark: never touched
        if cur_hash == prev:
            try:  # our untouched copy, the main file changed
                _atomic_write(target, text, 0o600)
                _atomic_write(sidecar, want + "\n", 0o600)
            except OSError as e:
                _log("%s: cannot refresh settings (%s)" % (target, type(e).__name__))
            return
        if not _valid_json(cur):  # our managed file got corrupted: keep it aside and rebuild
            try:
                os.replace(target, "%s.corrupt-%d" % (target, int(datetime.datetime.now().timestamp())))
            except OSError:
                pass
            _log("%s: generated settings was not valid JSON — backed up and rebuilt" % target)
            try:
                _atomic_write(target, text, 0o600)
                _atomic_write(sidecar, want + "\n", 0o600)
            except OSError:
                pass
            return
        return  # edited by the person (valid JSON): left alone
    try:
        _atomic_write(target, text, 0o600)
        _atomic_write(sidecar, want + "\n", 0o600)
    except OSError as e:
        _log("%s: cannot write settings.json (%s)" % (target, type(e).__name__))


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
    except OSError as e:
        _log("%s: cannot seed .claude.json (%s)" % (out, type(e).__name__))


def main_claude_dir() -> str:
    return os.environ.get("AIA_MAIN_CLAUDE_DIR") or os.path.expanduser("~/.claude")


def main_claude_json() -> str:
    return os.environ.get("AIA_MAIN_CLAUDE_JSON") or os.path.expanduser("~/.claude.json")


def prepare(claude_dir: str, main_claude: str = "", main_json: str = "") -> None:
    """Prepare `claude_dir` idempotently: shared symlinks, allow-listed settings, fresh `.claude.json`."""
    main_claude = main_claude or main_claude_dir()
    main_json = main_json or main_claude_json()
    real_dir, real_main = os.path.realpath(claude_dir), os.path.realpath(main_claude)
    if real_dir == real_main or real_main == os.path.commonpath([real_dir, real_main]):
        _log("%s: refusing to prepare the main config dir as a provider dir" % claude_dir)
        return
    try:
        os.makedirs(claude_dir, mode=0o700, exist_ok=True)
        os.chmod(claude_dir, 0o700)
    except OSError as e:
        _log("%s: cannot prepare dir (%s)" % (claude_dir, type(e).__name__))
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
