"""Provider (subscription alias) and family of a session and of a model."""

from __future__ import annotations

import datetime as dt
import os
import sqlite3

from .. import config
from .. import state


UNKNOWN_PROVIDER = "(unknown)"   # events of a session with no recipe, or whose launcher no provider names


MCODE_PREFIX = "mcode:"


DEFAULT_MCODE_PROVIDER = "minimax"


CODEX_PREFIX = "codex:"


DEFAULT_CODEX_PROVIDER = "codex"


OPENCODE_PREFIX = "opencode:"


DEFAULT_OPENCODE_PROVIDER = "opencode"


def _recipes():
    """({session_id: recipe}, {name: recipe}) of `{data}/recipes/*.json`; a missing folder is empty."""
    from .. import recipe
    by_sid, by_name = {}, {}
    try:
        names = sorted(os.listdir(state.data_dir("recipes")))
    except OSError:
        return by_sid, by_name
    for fn in names:
        if not fn.endswith(".json"):
            continue
        rec = recipe.read(fn[:-5])
        if not rec:
            continue
        sid, name = rec.get("session_id"), rec.get("name")
        if isinstance(sid, str) and sid:
            by_sid[sid] = rec
        if isinstance(name, str) and name:
            by_name[name] = rec
    return by_sid, by_name


def _subscription_map(cfg: dict) -> dict:
    """{basename(launcher): (alias, family)} of the config's subscriptions (limits.subscriptions); plain `claude` is
    always there."""
    from .. import limits
    m = {}
    try:
        subs = limits.subscriptions(cfg)
    except Exception:
        subs = []
    for s in subs:
        base = os.path.basename(s.get("launcher") or "")
        if base and base not in m:
            m[base] = (s["alias"], s["family"])
    m.setdefault("claude", ("claude", "claude"))
    return m


def _launcher_sub(cfg: dict, program: str, smap: dict | None = None):
    """(alias, family) of a launcher program. `program is None` — a launcher nothing names (like `launcher_unknown`)."""
    from .. import providers
    if program is None:
        return None
    smap = smap if smap is not None else _subscription_map(cfg)
    base = os.path.basename(program or "claude") or "claude"
    if base in smap:
        return smap[base]
    prov = base[len("claude-"):] if base.startswith("claude-") and base != "claude-" else base
    fam = providers.family_of(cfg, base)
    return prov, fam


def _provider_of(cfg: dict, sid: str, title, atitle, by_sid: dict, by_name: dict, smap: dict):
    """(alias, family) of a transcript session from its recipe: by session id, else by the role name it carries."""
    rec = by_sid.get(sid)
    if not rec:
        for name in (atitle, title):
            if isinstance(name, str) and name:
                rec = by_name.get(name)
                if rec:
                    break
    if not rec or rec.get("launcher_unknown"):
        return None
    program = rec.get("launcher")
    return _launcher_sub(cfg, program if isinstance(program, str) and program else "claude", smap)


def _dir_subs(cfg: dict, smap: dict) -> list:
    """[(claude config dir, (alias, family))] of the provider folders: the fallback for a session with no recipe (an
    ad-hoc `claude-<provider> -p …` run lands in the provider's own `claude/projects`)."""
    from .. import providers
    out = []
    prov = cfg.get("providers") if isinstance(cfg.get("providers"), dict) else {}
    for program in prov.values():
        if not isinstance(program, str) or not providers.provider_name_of(program):
            continue
        sub = _launcher_sub(cfg, program, smap)
        d = providers.claude_dir_for(cfg, program)
        if sub and d:
            d = os.path.normpath(os.path.abspath(os.path.expanduser(d)))
            if all(x[0] != d for x in out):
                out.append((d, sub))
    return out


def _dir_sub(path, dirs: list):
    """The (alias, family) of the provider folder that holds a transcript file, or None (the longest matching folder)."""
    if not isinstance(path, str) or not dirs:
        return None
    p = os.path.normpath(os.path.abspath(path))
    best = None
    for d, sub in dirs:
        if p.startswith(d + os.sep) and (best is None or len(d) > len(best[0])):
            best = (d, sub)
    return best[1] if best else None


def model_providers(cfg: dict | None = None) -> dict:
    """The configured model-name prefix -> subscription alias map (`usage.model_providers`), bad entries dropped."""
    cfg = cfg if cfg is not None else config.load()
    u = cfg.get("usage") if isinstance(cfg.get("usage"), dict) else {}
    mp = u.get("model_providers")
    if not isinstance(mp, dict):
        return {}
    return {k: v for k, v in mp.items() if isinstance(k, str) and k and isinstance(v, str) and v}


def model_provider(model, mp: dict) -> str:
    """The subscription alias a model name belongs to (`usage.model_providers`): case-sensitive prefix, longest wins."""
    if not isinstance(model, str) or not model or not mp:
        return ""
    for pre in sorted(mp, key=len, reverse=True):
        if model.startswith(pre):
            return mp[pre]
    return ""


FAMILY_PREFIX = "family:"


def alias_family(cfg: dict, alias: str) -> str:
    """The family of a subscription alias: `providers.family_of` on the alias itself when `limits.providers` names it,
    else on its launcher (`providers` table), else on the name."""
    from .. import providers
    lim = (cfg.get("limits") or {}).get("providers") if isinstance(cfg.get("limits"), dict) else None
    if isinstance(lim, dict) and alias in lim:
        return providers.family_of(cfg, alias)
    return providers.family_of(cfg, str(providers.table(cfg).get(alias) or alias))


_alias_family = alias_family


def map_family(cfg: dict, value: str) -> str:
    """The family a `usage.model_providers` value stands for: `family:<name>` is that family, else the alias's family."""
    return value[len(FAMILY_PREFIX):] if value.startswith(FAMILY_PREFIX) else alias_family(cfg, value)


def _map_sub(cfg: dict, value: str, default: tuple, cache: dict) -> tuple:
    """(alias, family) of an event whose model the map names: an alias value is its own subscription; a `family:` value
    gives the family and keeps the default alias only when that is of the same family (else no alias)."""
    if value not in cache:
        fam = map_family(cfg, value)
        if value.startswith(FAMILY_PREFIX):
            cache[value] = (default[0] if default[1] == fam else None, fam)
        else:
            cache[value] = (value, fam)
    return cache[value]


def _resolve_providers(con: sqlite3.Connection, cfg: dict) -> None:
    """Attribute the events that have no provider yet to the subscription of their session's recipe (`provider` = alias,
    `family` = family). A session with no recipe, or one whose launcher nothing names, stays unknown (NULL). Then the
    model map `usage.model_providers` fills in events of another (or no) family: a model prefix names its subscription
    alias; an event whose family already equals the alias's family keeps the provider its launcher gave it — a second
    subscription of the same family (`go-b`) stays itself, while an old `minimax` event on a `go` model is re-attributed
    to `go`."""
    by_sid, by_name = _recipes()
    smap = _subscription_map(cfg)
    meta = {}
    for sid, title, atitle in con.execute("SELECT sid,title,atitle FROM files WHERE side=0"):
        if sid not in meta or (not meta[sid][1] and atitle) or (not meta[sid][0] and title):
            meta[sid] = (title, atitle)
    done = {}
    dirs = _dir_subs(cfg, smap)
    for path, sid in con.execute("SELECT path,sid FROM files").fetchall():
        if isinstance(path, str) and path.startswith((MCODE_PREFIX, CODEX_PREFIX)):
            continue
        if sid not in done:
            title, atitle = meta.get(sid, (None, None))
            done[sid] = _provider_of(cfg, sid, title, atitle, by_sid, by_name, smap)
        sub = done[sid] or _dir_sub(path, dirs)
        if sub:
            con.execute("UPDATE events SET provider=?,family=? WHERE file=? AND provider IS NULL", (sub[0], sub[1], path))
    mp = model_providers(cfg)
    if mp:
        subs: dict = {}
        for (model,) in con.execute("SELECT DISTINCT model FROM events WHERE model IS NOT NULL").fetchall():
            value = model_provider(model, mp)
            if not value:
                continue
            if value not in subs:
                fam = map_family(cfg, value)
                subs[value] = (None if value.startswith(FAMILY_PREFIX) else value, fam)
            alias, fam = subs[value]
            # the map is only a fallback: an event of the map's family keeps the provider its launcher (recipe) gave it;
            # another or no family is re-attributed (to the alias; a `family:` value leaves the alias empty)
            con.execute("UPDATE events SET provider=?,family=? WHERE model=? AND COALESCE(family,'')<>?",
                        (alias, fam, model, fam))


def repair_families(con: sqlite3.Connection, cfg: dict, db: str | None = None) -> int:
    """Rows whose stored `family` disagrees with the family rule of their provider (`providers.family_of`: `go-b/go-b`
    → `go`, an old `claude-ams2/ams2` → `claude`, an identity `l17-devops` → `claude`) get the rule's family. Idempotent. Before the first change the file is
    copied once to `<db>.bak-<date>` (the sqlite backup API). Returns the number of events repaired."""
    todo = [(p, fam, alias_family(cfg, p)) for (p, fam) in
            con.execute("SELECT DISTINCT provider, family FROM events WHERE provider IS NOT NULL").fetchall()]
    todo = [(p, fam, f) for p, fam, f in todo if f and f != fam]
    if not todo:
        return 0
    if db:
        bak = "%s.bak-%s" % (db, dt.date.today().isoformat())
        if not os.path.exists(bak):
            con.commit()
            dst = sqlite3.connect(bak)
            try:
                con.backup(dst)
            finally:
                dst.close()
            os.chmod(bak, 0o600)
    n = 0
    for p, fam, f in todo:
        n += con.execute("UPDATE events SET family=? WHERE provider=? AND family IS ?", (f, p, fam)).rowcount
    return n
