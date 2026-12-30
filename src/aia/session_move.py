"""Bringing a session's files in line with its provider at start (desired vs actual).

Choosing a provider — the panel, `aia session set provider=…`, `aia session move` — only records the desired state in
the recipe (`providers.apply`). The files follow when the session starts: every start point (`restart._run`,
`tab.cmd_open`, `tab.cmd_bg`, `compact.relaunch_bg`) asks `reconcile` first. One place owns what a provider switch means
for the files:
- the transcript `<sid>.jsonl` and its sidecar dir `<sid>/` (subagents, tool-results) move from the config dir they
  actually live in (the provider dir the recipe recorded, else the newest copy) to the target provider's own config dir,
  keeping the project dir name; same filesystem — `os.rename`, otherwise copy + size check + remove; a copy of the
  session already in the target that is older than the source is renamed to `<file>.stale-<UTC>` and the move goes on;
  one that is newer or the same age refuses the start (MoveError) — never guessed, never overwritten;
- the session's cwd is marked trusted in the target `.claude.json`;
- the token accounting follows the file: `usage.db` rows of the old path (files, events, toolcalls, compacts; sidecar
  subagent files too) get the new path in one transaction, so the next `aia usage update` continues from the same offset
  instead of reading the whole transcript again and no numbers are lost or doubled;
- a session `model` setting that belongs to another family (`usage.model_providers`) is reset to the target provider's
  default model — a MiniMax model left in a Go session is a 400 from the gateway.
"""

from __future__ import annotations

import glob
import json
import os
import shutil
import sqlite3
import time
from typing import Callable, List, Optional

from . import claude, config, limits, provider_dir, providers, recipe, session_settings, usage

USAGE_TABLES = (("files", "path"), ("events", "file"), ("toolcalls", "file"), ("compacts", "file"))


class MoveError(Exception):
    pass


def _config_dirs(cfg: dict) -> List[str]:
    """Every config dir: main first, then provider dirs (`claude.config_dirs`; `AIA_PROJECTS` pins one projects root)."""
    env = os.environ.get("AIA_PROJECTS")
    if env:
        pd = os.path.abspath(env)
        if os.path.basename(pd) == "projects":
            return [os.path.dirname(pd)]
        return []
    return claude.config_dirs(cfg)


def _copies(cfg: dict, sid: str) -> list:
    """[(mtime, path, config_dir)] of every copy of the session transcript in every config dir."""
    hits = []
    for cd in _config_dirs(cfg):
        for p in glob.glob(os.path.join(cd, "projects", "*", sid + ".jsonl")):
            try:
                hits.append((os.path.getmtime(p), p, cd))
            except OSError:
                pass
    return hits


def _newest(hits: list):
    return sorted(hits, key=lambda h: (h[0], h[1]), reverse=True)[0] if hits else None


def _actual_dir(rec: dict) -> str:
    """The config dir the session actually ran in: the recipe's observed `claude_dir`; the main dir for an
    environment-read recipe without one; "" — unknown (the newest copy decides)."""
    if "claude_dir" in rec:
        v = rec.get("claude_dir") or ""
        return os.path.expanduser(v) if v else provider_dir.main_claude_dir()
    if rec.get("env_read"):
        return provider_dir.main_claude_dir()
    return ""


def _source(cfg: dict, sid: str, rec: dict):
    """(the copy the session actually lives in — (mtime, path, config_dir) or None, all copies)."""
    hits = _copies(cfg, sid)
    if not hits:
        return None, hits
    ad = _actual_dir(rec)
    if ad:
        inside = [h for h in hits if os.path.realpath(h[2]) == os.path.realpath(ad)]
        if inside:
            return _newest(inside), hits
    return _newest(hits), hits


def _stale_name(path: str) -> str:
    """`<path>.stale-<UTC>` (a suffix -2, -3… when taken)."""
    ts = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    cand = "%s.stale-%s" % (path, ts)
    n = 2
    while os.path.exists(cand):
        cand = "%s.stale-%s-%d" % (path, ts, n)
        n += 1
    return cand


def _move_file(src: str, dst: str) -> None:
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.exists(dst):
        raise MoveError("target already has %s" % dst)
    try:
        os.rename(src, dst)
    except OSError:
        tmp = dst + ".aia-moving"
        shutil.copyfile(src, tmp)
        if os.path.getsize(tmp) != os.path.getsize(src):
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise MoveError("size differs after copy: %s" % src)
        shutil.copystat(src, tmp)
        os.replace(tmp, dst)
        os.remove(src)


def _move_dir(src: str, dst: str) -> None:
    if not os.path.isdir(src):
        return
    if os.path.exists(dst):
        raise MoveError("target already has %s" % dst)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    try:
        os.rename(src, dst)
    except OSError:
        shutil.copytree(src, dst)
        shutil.rmtree(src)


def _trust(target_dir: str, cwd: str) -> None:
    if not cwd:
        return
    if os.path.realpath(target_dir) == os.path.realpath(provider_dir.main_claude_dir()):
        path = provider_dir.main_claude_json()
    else:
        provider_dir.prepare(target_dir)
        path = os.path.join(target_dir, ".claude.json")
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        if not isinstance(d, dict):
            return
    except (OSError, ValueError):
        d = {}
    proj = d.setdefault("projects", {}) if isinstance(d.get("projects", {}), dict) else d.setdefault("projects", {})
    if cwd not in proj:
        proj[cwd] = {"hasTrustDialogAccepted": True}
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)


def _usage_follow(old: str, new: str, old_side: str, new_side: str) -> list:
    """Rewrite the old transcript path (and sidecar prefix) in usage.db rows; returns [(table, old_path, new_path)]."""
    db = usage.db_path()
    if not os.path.exists(db):
        return []
    done = []
    try:
        con = sqlite3.connect(db, timeout=5)
        try:
            for table, col in USAGE_TABLES:
                try:
                    rows = [r[0] for r in con.execute(
                        "SELECT DISTINCT %s FROM %s WHERE %s=? OR %s LIKE ?" % (col, table, col, col),
                        (old, old_side + os.sep + "%"))]
                except sqlite3.Error:
                    continue
                for p in rows:
                    if not isinstance(p, str):
                        continue
                    np = new if p == old else new_side + p[len(old_side):]
                    if p == np:
                        continue
                    con.execute("UPDATE %s SET %s=? WHERE %s=?" % (table, col, col), (np, p))
                    done.append((table, p, np))
            con.commit()
        finally:
            con.close()
    except sqlite3.Error:
        return []
    return done


def _family(cfg: dict, alias: str) -> str:
    return usage.map_family(cfg, alias)


def _launcher_family(cfg: dict, launcher: str) -> str:
    return providers.family_of(cfg, launcher or "claude")


def _model_plan(cfg: dict, name: str, launcher: str) -> Optional[tuple]:
    """(old, new) when the session's model belongs to another family than the target launcher; None otherwise."""
    model = session_settings.model_of(name)
    if not model:
        return None
    mp = usage.model_providers(cfg)
    alias = usage.model_provider(model, mp)
    if not alias:
        return None
    fam = _family(cfg, alias)
    tfam = _launcher_family(cfg, launcher)
    if not fam or not tfam or fam == tfam:
        return None
    default = str((providers.profile_for(launcher, cfg) or {}).get("model") or "")
    return model, default


def _int(v) -> Optional[int]:
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def _window_warnings(cfg: dict, name: str, launcher: str, model: str) -> List[str]:
    """Disagreements of the window before a switch (reported, never rewritten): the target profile's env and its
    ceiling (`<provider>.aia.json` `max_context`, the config object's `window`), and the session's own window setting
    or the role's tiers window against them. Every line starts with `window:`."""
    from . import launch, tiers
    base = os.path.basename(launcher or "")
    if not base.startswith("claude-") or base == "claude-":
        return []  # plain Claude Code: no provider window to agree with
    out: List[str] = []
    profile = providers.profile_for(launcher, cfg) or {}
    if not profile:
        return ["window: %s has no provider profile — the window and model of the target are not checked" % launcher]
    model = launch.resolve_model(model, profile) if model else str(profile.get("model") or "")
    ceil, _csrc = launch.ceiling_of(cfg, launcher, profile, model) if model else (None, "")
    own = _int((profile.get("env") or {}).get(launch.WINDOW))
    preset = _int((providers.provider_object(cfg, base[len("claude-"):]) or {}).get("window"))
    rec = recipe.read(name) or {}
    sw = session_settings.window_in(rec.get("settings"))
    tw = tiers.window(cfg, name)
    want, layer = (sw, "session") if sw else (tw, "tiers") if tw else (None, "")
    if model and not ceil and (want or own):
        out.append("window: %s has no known ceiling (aia.max_context) for model %s — the window is not checked"
                   % (launcher, model))
    if own and ceil and own != ceil:
        out.append("window: %s profile env %s=%d disagrees with the ceiling %d of %s" % (launcher, launch.WINDOW, own, ceil, model))
    if preset and own and preset != own:
        out.append("window: %s config window %d disagrees with profile env %s=%d" % (launcher, preset, launch.WINDOW, own))
    ref = ceil or own
    if want and ceil and want > ceil:
        out.append("window: %s session window %d (%s) exceeds the ceiling %d of %s — the launch will clamp it to %d"
                   % (launcher, want, layer, ceil, model, ceil))
    elif want and own and not ceil and want > own:
        out.append("window: %s session window %d (%s) exceeds profile env %s=%d and %s has no ceiling"
                   % (launcher, want, layer, launch.WINDOW, own, model or "the model"))
    elif sw and ref and sw != ref:
        out.append("window: %s session window %d differs from the provider's %d — the launch will use %d"
                   % (launcher, sw, ref, sw))
    return out


def reconcile(cfg: dict, name: str, launcher: str, dry: bool, say: Callable[[str], None],
              sid: Optional[str] = None, cwd: Optional[str] = None, files: bool = True,
              warn: bool = True, reset_model: bool = True) -> dict:
    """Bring the files of `name` in line with `launcher` — the desired state (from the recipe; every start point
    calls this). Actual run returns a rollback record; raises MoveError on failure or when the target already holds a
    copy that is newer or the same age as the source. dry — only say what would be done (nothing written; a conflict
    is reported, not raised). files=False — model reset, trust, the conflict check and the window warnings only (the
    caller moves the files once the old process has stopped); warn=False — no window warnings; reset_model=False — the
    caller chose a model for this launch, the session's own model setting is left alone."""
    rec = recipe.read(name) or {}
    sid = (rec.get("session_id") or "") if sid is None else sid
    cwd = (rec.get("cwd") or "") if cwd is None else cwd
    target = providers.claude_dir_for(cfg, launcher) or provider_dir.main_claude_dir()
    mplan = _model_plan(cfg, name, launcher) if reset_model else None
    src = dst = None
    stale = []  # [(path in the target, its .stale-<UTC> name)] — older copies the move replaces
    if sid and not os.environ.get("AIA_PROJECTS"):  # `AIA_PROJECTS`: one projects root for every provider — nothing to move
        source, hits = _source(cfg, sid, rec)
        if source and os.path.realpath(source[2]) != os.path.realpath(target):
            rel = os.path.relpath(source[1], os.path.join(source[2], "projects"))
            src, dst = source[1], os.path.join(target, "projects", rel)
            tcopies = sorted([h for h in hits if os.path.realpath(h[2]) == os.path.realpath(target)],
                             key=lambda h: (h[0], h[1]), reverse=True)
            if tcopies:
                tc = tcopies[0]
                if tc[0] >= source[0]:
                    msg = "target already has %s (newer or the same age as %s)" % (tc[1], src)
                    if dry:
                        say("(dry) the next start will refuse: " + msg)
                        src = dst = None
                    else:
                        raise MoveError(msg)
                else:
                    stale.append((tc[1], _stale_name(tc[1])))
                    tside = tc[1][:-6]
                    if os.path.isdir(tside):
                        stale.append((tside, _stale_name(tside)))
    if warn and (dry or src or mplan):
        wmodel = (mplan[1] if mplan else session_settings.model_of(name)) or ""
        for w in _window_warnings(cfg, name, launcher, wmodel):
            say(("(dry) " + w) if dry else w)
    if dry:
        if src:
            for old, new in stale:
                say("(dry) would rename the older target %s → %s" % (old, new))
            say("(dry) would move the transcript %s → %s" % (src, dst))
        if mplan:
            say("(dry) would reset session model %r (another provider family) → %r" % mplan)
        return {}
    rollback = {"moves": [], "stale": [], "usage": [], "model": None, "name": name}
    try:
        if files and src:
            for old, new in stale:
                os.rename(old, new)
                rollback["stale"].append((new, old))
            _move_file(src, dst)
            rollback["moves"].append((src, dst))
            old_side, new_side = src[:-6], dst[:-6]
            if os.path.isdir(old_side):
                if os.path.exists(new_side):
                    st = _stale_name(new_side)
                    os.rename(new_side, st)
                    rollback["stale"].append((st, new_side))
                _move_dir(old_side, new_side)
                rollback["moves"].append((old_side, new_side))
            rollback["usage"] = _usage_follow(src, dst, old_side, new_side)
            say("transcript moved: %s → %s" % (src, dst))
        _trust(target, cwd)
        if mplan:
            old_model, new_model = mplan
            session_settings.set_value(name, "model", new_model or None)
            rollback["model"] = (old_model,)
            say("session model %r is of another provider family — reset to %r" % (old_model, new_model or "default"))
    except Exception as e:
        rollback_now(rollback)
        if isinstance(e, MoveError):
            raise
        raise MoveError(str(e))
    return rollback


def rollback_now(rollback: dict) -> None:
    """Undo a `reconcile` that could not be finished (best effort)."""
    if not rollback:
        return
    for s, d in reversed(rollback.get("moves") or []):
        try:
            if os.path.isdir(d):
                os.rename(d, s)
            elif os.path.isfile(d):
                os.rename(d, s)
        except OSError:
            pass
    for cur, orig in reversed(rollback.get("stale") or []):
        try:
            if os.path.exists(cur) and not os.path.exists(orig):
                os.rename(cur, orig)
        except OSError:
            pass
    for table, old, new in reversed(rollback.get("usage") or []):
        try:
            db = usage.db_path()
            con = sqlite3.connect(db, timeout=5)
            col = dict(USAGE_TABLES).get(table) or "path"
            con.execute("UPDATE %s SET %s=? WHERE %s=?" % (table, col, col), (old, new))
            con.commit()
            con.close()
        except sqlite3.Error:
            pass
    if rollback.get("model"):
        try:
            session_settings.set_value(rollback["name"], "model", rollback["model"][0])
        except Exception:
            pass
