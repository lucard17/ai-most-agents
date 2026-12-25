"""`aia config check` and `aia config show [--source] [key]`: the configuration's problems and where each value comes from.

check  prints every line of `cfg["_errors"]` (broken JSON, wrong type, unknown top-level key); exit 1 if any.
show   prints `key = value` for every schema key (or the keys under `key`); `--source` adds `default`, `user` or `project`.
       Values of keys whose name holds key / token / secret / password are never printed: `(set)`.
"""

from __future__ import annotations

import json
import os
import re
import sys

from . import config

USAGE = "usage: aia config check | aia config show [--source] [key]"
_SECRET = re.compile(r"(key|token|secret|password)(?!s\b)", re.I)


def _is_secret(path: str) -> bool:
    return bool(_SECRET.search(path))


def _mask(path: str, value):
    """`value` as printable JSON; a secret-named path (or any secret-named key inside an object) is hidden."""
    if isinstance(value, dict):
        return {k: _mask(f"{path}.{k}", v) for k, v in value.items()}
    if _is_secret(path.rsplit(".", 1)[-1]) and value not in (None, "", [], {}):
        return "(set)"
    return value


def _leaves(cfg: dict) -> dict:
    """Every schema path plus the top-level objects that are not in the schema (providers' own objects), as {path: value}."""
    out = {}
    for path in config.SCHEMA:
        found, value = config._walk(cfg, path)
        if found:
            out[path] = value
    for name, value in cfg.items():
        if name not in config.DEFAULTS and not name.startswith("_"):
            out[name] = value
    return out


def _sources(root: str) -> list:
    """[(label, raw)] weakest first, for the layers that exist."""
    out = []
    for label, path in zip(("user", "project"), config.layer_paths(root)):
        if os.path.isfile(path):
            out.append((label, config._read(path)))
    return out


def _source_of(path: str, layers: list) -> str:
    src = "default"
    for label, raw in layers:
        found, _ = config._walk(raw, path)
        if found:
            src = label
    return src


def check(argv: list) -> int:
    cfg = config.load()
    errs = cfg.get("_errors") or []
    for line in errs:
        print(line)
    if not errs:
        print("config: ok")
    return 1 if errs else 0


def show(argv: list) -> int:
    want_source = "--source" in argv
    rest = [a for a in argv if a != "--source"]
    if len(rest) > 1 or any(a.startswith("-") for a in rest):
        print(USAGE, file=sys.stderr)
        return 2
    cfg = config.load()
    leaves = _leaves(cfg)
    layers = _sources(cfg["_root"]) if want_source else []
    if rest:
        key = rest[0].strip(".")
        leaves = {p: v for p, v in leaves.items() if p == key or p.startswith(key + ".")}
        if not leaves:  # a path inside an open object: `usage.weights.input`
            found, value = config._walk(cfg, key)
            if found:
                leaves = {key: value}
        if not leaves:
            print("aia config: no such key %r" % key, file=sys.stderr)
            return 1
    for path, value in sorted(leaves.items()):
        shown = json.dumps(_mask(path, value), ensure_ascii=False, sort_keys=True)
        src = "  (%s)" % _source_of(path, layers) if want_source else ""
        print("%s = %s%s" % (path, shown, src))
    return 0


def main(argv: list) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(USAGE, file=sys.stderr if not argv else sys.stdout)
        return 2 if not argv else 0
    if argv[0] == "check" and len(argv) == 1:
        return check(argv[1:])
    if argv[0] == "show":
        return show(argv[1:])
    print(USAGE, file=sys.stderr)
    return 2
