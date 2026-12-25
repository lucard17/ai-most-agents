"""`aia usage …` command line."""

from __future__ import annotations

import json
import os
import sqlite3
import sys

from .. import config
from .. import usage as _pkg   # patched names (BUSY_TIMEOUT, scan, ...) are looked up on the package
from .db import db_path, safe_error
from .render import _compare_text, _provider_text, _providers_text, _text, _tz_from_config
from .views import compare_view, compute, provider_view, providers_view


def main(argv: list) -> int:
    cmd = argv[0] if argv else ""
    rest = argv[1:]
    if cmd in ("update", "rebuild") and not rest:
        try:
            s = _pkg.update(rebuild=cmd == "rebuild")
        except (sqlite3.Error, OSError) as e:
            print("aia usage: %s" % safe_error(e), file=sys.stderr)
            return 1
        print("%s: files checked %d, unchanged %d, read %d, rewritten %d, trimmed %d, skipped %d, bytes read %d, new events %d" % (
            cmd, s["checked"], s["unchanged"], s["read"], s["rewritten"], s["trimmed"], s["skipped"], s["bytes"], s["events"]))
        if s["repaired"]:
            print("repaired family of %d events" % s["repaired"])
        return 0
    if cmd == "providers":
        days, as_json, i = 14, False, 0
        try:
            while i < len(rest):
                if rest[i] == "--json":
                    as_json = True
                elif rest[i] == "--days" and i + 1 < len(rest):
                    days = int(rest[i + 1])
                    i += 1
                else:
                    raise ValueError(rest[i])
                i += 1
        except ValueError as e:
            print("aia usage providers: bad argument %s" % e, file=sys.stderr)
            return 2
        if not os.path.exists(db_path()):
            print("aia usage: no database yet — run `aia usage update` first", file=sys.stderr)
            return 1
        con = sqlite3.connect(db_path(), timeout=_pkg.BUSY_TIMEOUT)
        try:
            rep = providers_view(con, days)
        finally:
            con.close()
        print(json.dumps(rep, indent=1) if as_json else _providers_text(rep))
        return 0
    if cmd in ("provider", "compare"):
        days, as_json, allow_all, i, alias = 14, False, False, 0, None
        try:
            while i < len(rest):
                if rest[i] == "--json":
                    as_json = True
                elif rest[i] == "--all":
                    allow_all = True
                elif rest[i] == "--days" and i + 1 < len(rest):
                    days = int(rest[i + 1])
                    i += 1
                elif cmd == "provider" and alias is None and not rest[i].startswith("-"):
                    alias = rest[i]
                else:
                    raise ValueError(rest[i])
                i += 1
            if cmd == "provider" and not alias:
                raise ValueError("<alias>")
        except ValueError as e:
            print("aia usage %s: bad argument %s" % (cmd, e), file=sys.stderr)
            return 2
        if not os.path.exists(db_path()):
            print("aia usage: no database yet — run `aia usage update` first", file=sys.stderr)
            return 1
        anch = {}
        if not allow_all:
            try:
                from .. import limits
                anch = limits.anchors(config.load())
            except Exception:
                anch = {}
        con = sqlite3.connect(db_path(), timeout=_pkg.BUSY_TIMEOUT)
        try:
            if cmd == "provider":
                rep = provider_view(con, alias, days, anchor=anch.get(alias))
            else:
                rep = compare_view(con, days, anchors=anch)
        finally:
            con.close()
        print(json.dumps(rep, indent=1) if as_json else (_provider_text(rep) if cmd == "provider" else _compare_text(rep)))
        return 0
    if cmd == "report":
        cfg = config.load()
        days, top, tzflag, as_json, i = 14, 25, None, False, 0
        try:
            while i < len(rest):
                if rest[i] == "--json":
                    as_json = True
                elif rest[i] in ("--days", "--tz", "--top") and i + 1 < len(rest):
                    if rest[i] == "--days":
                        days = int(rest[i + 1])
                    elif rest[i] == "--top":
                        top = int(rest[i + 1])
                    else:
                        tzflag = rest[i + 1]
                    i += 1
                else:
                    raise ValueError(rest[i])
                i += 1
            spec, tz = _tz_from_config(cfg, tzflag)
        except ValueError as e:
            print("aia usage report: bad argument %s" % e, file=sys.stderr)
            return 2
        if not os.path.exists(db_path()):
            print("aia usage: no database yet — run `aia usage update` first", file=sys.stderr)
            return 1
        con = sqlite3.connect(db_path(), timeout=_pkg.BUSY_TIMEOUT)
        try:
            rep = compute(con, days, tz, spec, cfg=cfg)
        finally:
            con.close()
        print(json.dumps(rep, indent=1) if as_json else _text(rep, top))
        return 0
    print((_pkg.__doc__ or "").strip(), file=sys.stderr)
    return 2
