"""`aia provider disable <alias> --move-to <target> [--dry] [--keep-config]` — retire one provider by its NAME.

Every session whose recipe names the provider (its `provider` alias, or a launcher the config maps to it) is moved
to the target with `providers.apply` — the recipe now names the target; the transcript, its sidecar and a model of
another family follow at the session's next start (`session_move.reconcile`). A live session is not touched while it
runs: it is listed and keeps running on the old provider until it stops. Role files (`tab.agent_dirs`) that still name
the old provider in their frontmatter (`provider:`, or the launcher word in `launch:` — an older habit: a role file no
longer names a provider) are listed — removing it is the person's to do. Then the alias is removed from the user config's
`providers` table (a backup file is written
first); the provider object itself stays as plain data. `--keep-config` leaves the config alone, `--dry` only reports.

Exit: 0 everything moved (or nothing matched), 1 something was left (a live session, a failed write, a role file
naming the alias), 2 usage or an unknown provider.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
from typing import List, Optional, Tuple

from . import claude, config, locks, providers, recipe, state

USAGE = "usage: aia provider disable <alias> --move-to <target-provider> [--dry] [--keep-config]"


def _parse(argv: List[str]):
    alias = target = ""
    dry = keep = False
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("--dry", "--dry-run"):
            dry = True
        elif a == "--keep-config":
            keep = True
        elif a == "--move-to":
            if i + 1 >= len(argv):
                return None
            target = argv[i + 1]
            i += 1
        elif a.startswith("--move-to="):
            target = a.split("=", 1)[1]
        elif a.startswith("-") or alias:
            return None
        else:
            alias = a
        i += 1
    return (alias, target, dry, keep) if alias and target else None


def _recipes() -> List[Tuple[str, dict]]:
    """(name, recipe) of every recipe that names a provider (its `provider` alias from the config)."""
    out = []
    try:
        names = sorted(os.listdir(state.data_dir("recipes")))
    except OSError:
        return out
    for fn in names:
        if not fn.endswith(".json") or not recipe.NAME_OK.match(fn[:-5]):
            continue
        rec = recipe.read(fn[:-5])
        if rec and rec.get("provider"):
            out.append((fn[:-5], rec))
    return out


def _frontmatter_line(path: str, key: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return ""
    if lines and lines[0].strip() == "---":
        for line in lines[1:]:
            if line.strip() == "---":
                break
            if line.startswith(key + ":"):
                return line.split(":", 1)[1].strip()
    return ""


def _role_files(cfg: dict, alias: str, launcher: str) -> List[str]:
    """Role files that still carry the provider in their frontmatter (an older habit — a role file no longer names a
    provider: the session's provider lives in its recipe): `provider: alias`, or the launcher word in `launch:`."""
    out = []
    base = os.path.basename(launcher or "")
    for d in (cfg.get("tab") or {}).get("agent_dirs") or []:
        path_dir = config.expand(str(d), cfg["_root"])
        try:
            names = sorted(os.listdir(path_dir))
        except OSError:
            continue
        for fn in names:
            if not fn.endswith(".md"):
                continue
            f = os.path.join(path_dir, fn)
            prov = _frontmatter_line(f, "provider")
            if prov == alias:
                out.append(f)
                continue
            line = _frontmatter_line(f, "launch")
            first = line.split()[0] if line.split() else ""
            if first and base and os.path.basename(first) == base:
                out.append(f)
    return out


def _remove_from_config(alias: str, dry: bool, say) -> str:
    """Remove the alias from the user config's `providers` table (a backup beside it first). -> "" or a note."""
    path = os.path.join(config.config_home(), "config.json")
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError) as e:
        return "cannot read %s (%s): the alias is left in the config" % (path, type(e).__name__)
    table = raw.get("providers") if isinstance(raw, dict) else None
    if not isinstance(table, dict) or alias not in table:
        return ""  # the alias is not in the user config (a project file or nothing to remove)
    if dry:
        say("(dry) would remove providers.%s from %s" % (alias, path))
        return ""
    bak = "%s.bak-%s-disable-%s" % (path, time.strftime("%Y%m%d-%H%M%S"), alias)
    try:
        shutil.copy2(path, bak)
        table = dict(table)
        table.pop(alias, None)
        raw = dict(raw, providers=table)
        mode = os.stat(path).st_mode & 0o777
        locks.atomic_write(path, json.dumps(raw, ensure_ascii=False, indent=2) + "\n", mode)
    except OSError as e:
        return "cannot write %s (%s): the alias is left in the config" % (path, e.strerror or e)
    say("config: providers.%s removed from %s (backup %s)" % (alias, path, bak))
    return ""


def disable(argv: List[str], cfg: Optional[dict] = None, say=print) -> int:
    opts = _parse(argv)
    if not opts:
        print(USAGE, file=sys.stderr)
        return 2
    alias, target, dry, keep_config = opts
    cfg = config.load() if cfg is None else cfg
    if providers.resolve(cfg, alias) is None:
        say(providers.unknown(cfg, alias))
        return 2
    if providers.resolve(cfg, target) is None:
        say(providers.unknown(cfg, target))
        return 2
    old_launcher = providers.resolve(cfg, alias) or ""
    if alias == target:
        say("provider %s: the source and the target are the same" % alias)
        return 2
    if old_launcher == "claude":
        say("provider %s is plain claude: there is no launcher to retire — change the sessions one by one" % alias)
        return 2

    live = {r.get("name") for r in claude.live() if r.get("name")}
    moved: List[str] = []
    failed: List[str] = []
    stayed: List[str] = []
    matched = [(n, r) for n, r in _recipes() if r.get("provider") == alias]
    for name, rec in matched:
        if name in live:
            stayed.append(name)
            say("%s: live — not moved while it runs (stop it, then `aia session move %s %s`)" % (name, name, target))
            continue
        said: List[str] = []
        rc = providers.apply(cfg, name, target, dry, said.append)
        for line in said:
            say("%s: %s" % (name, line))
        if rc:
            failed.append(name)
        elif not dry:
            moved.append(name)

    roles = _role_files(cfg, alias, old_launcher)
    for f in roles:
        say("role file still names provider %s: %s — remove it: the session's provider lives in its recipe, not in the "
            "role file" % (alias, f))

    note = ""
    if not keep_config:
        note = _remove_from_config(alias, dry, say)
    if note:
        say(note)

    if dry:
        say("(dry) provider %s: %d session(s) would move to %s, %d live left, %d role file(s) name it"
            % (alias, len(matched) - len(stayed), target, len(stayed), len(roles)))
        return 1 if (failed or note) else 0
    say("provider %s → %s: %d session(s) moved, %d live left, %d failed"
        % (alias, target, len(moved), len(stayed), len(failed)))
    return 1 if (stayed or failed or note or roles) else 0
