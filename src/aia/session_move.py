"""Moving a session's conversation to another provider config dir (called by `providers.apply` on every provider switch).

One place owns what a provider switch means for the files:
- the transcript `<sid>.jsonl` and its sidecar dir `<sid>/` (subagents, tool-results) are moved from the config dir
  they live in (the main `~/.claude` or another provider's `claude/`) to the target provider's own config dir, keeping
  the project dir name; same filesystem — `os.rename`, otherwise copy + size check + remove; an existing target is left
  alone and reported (never overwritten);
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


def _find_source(cfg: dict, sid: str, target_dir: str) -> Optional[tuple]:
    """(path, config_dir) of the live transcript of `sid`: the newest copy in any config dir except the target."""
    tgt = os.path.realpath(target_dir)
    hits = []
    for cd in _config_dirs(cfg):
        if os.path.realpath(cd) == tgt:
            continue
        for p in glob.glob(os.path.join(cd, "projects", "*", sid + ".jsonl")):
            try:
                hits.append((os.path.getmtime(p), p, cd))
            except OSError:
                pass
    if not hits:
        return None
    hits.sort(reverse=True)
    return hits[0][1], hits[0][2]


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
    for s in limits.subscriptions(cfg):
        if s.get("alias") == alias:
            return str(s.get("family") or "")
    obj = providers.provider_object(cfg, alias) or {}
    return str(obj.get("family") or obj.get("preset") or alias)


def _launcher_family(cfg: dict, launcher: str) -> str:
    base = os.path.basename(launcher or "claude") or "claude"
    prov = base[len("claude-"):] if base.startswith("claude-") and base != "claude-" else base
    obj = providers.provider_object(cfg, prov) or {}
    fam = obj.get("family") if isinstance(obj.get("family"), str) and obj.get("family") else ""
    if not fam:
        fam = obj.get("preset") if isinstance(obj.get("preset"), str) and obj.get("preset") else prov
    return str(fam)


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
    rw = claude.session_setting(rec.get("session_id") or "")
    tw = tiers.window(cfg, name)
    want, layer = (sw, "session") if sw else (rw, "recipe") if rw else (tw, "tiers") if tw else (None, "")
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


def move(cfg: dict, name: str, launcher: str, dry: bool, say: Callable[[str], None]) -> dict:
    """Prepare the files of `name` for `launcher`. Actual run returns a rollback record; raises MoveError on failure.
    dry — only report what would be done (nothing written)."""
    rec = recipe.read(name) or {}
    sid = rec.get("session_id") or ""
    cwd = rec.get("cwd") or ""
    target = providers.claude_dir_for(cfg, launcher) or provider_dir.main_claude_dir()
    src = _find_source(cfg, sid, target) if sid else None
    mplan = _model_plan(cfg, name, launcher)
    wmodel = (mplan[1] if mplan else session_settings.model_of(name)) or ""
    wwarn = _window_warnings(cfg, name, launcher, wmodel)
    for w in wwarn:
        say(("(dry) " + w) if dry else w)
    if dry:
        if src:
            rel = os.path.relpath(src[0], os.path.join(src[1], "projects"))
            say("(dry) would move the transcript %s → %s" % (src[0], os.path.join(target, "projects", rel)))
        if mplan:
            say("(dry) would reset session model %r (another provider family) → %r" % mplan)
        return {}
    rollback = {"moves": [], "usage": [], "model": None, "name": name}
    try:
        if src:
            s = src[0]
            rel = os.path.relpath(s, os.path.join(src[1], "projects"))
            d = os.path.join(target, "projects", rel)
            _move_file(s, d)
            rollback["moves"].append((s, d))
            old_side, new_side = s[:-6], d[:-6]
            if os.path.isdir(old_side):
                _move_dir(old_side, new_side)
                rollback["moves"].append((old_side, new_side))
            rollback["usage"] = _usage_follow(s, d, old_side, new_side)
            say("transcript moved: %s → %s" % (s, d))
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
    """Undo a `move` that could not be finished (best effort)."""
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
