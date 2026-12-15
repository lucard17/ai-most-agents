"""aia key — one DeepSeek token per agent, kept in the key file of the user config ("deepseek": {"key_file", "key_var_template"}).

  aia key set <agent> [--stdin]   save the token (typed hidden at the prompt, or read from stdin); replaces an old one
  aia key rm <agent>              remove the agent's token
  aia key ls [<agent> …]          which agents have a token (never prints a token; a short fingerprint tells two apart)
  aia key path                    the key file and the variable name pattern in use

The file is created with mode 600, written atomically, and every other line of it is kept as it was.
"""

from __future__ import annotations

import getpass
import hashlib
import os
import re
import sys
import tempfile

from . import config, deepseek

DEFAULT_TEMPLATE = "DEEPSEEK_KEY_{AGENT}"


def _setup() -> tuple[str, str]:
    d = config.load().get("deepseek") or {}
    path = os.path.expanduser(str(d.get("key_file") or ""))
    tmpl = str(d.get("key_var_template") or DEFAULT_TEMPLATE)
    return path, tmpl


def var_of(agent: str, tmpl: str) -> str:
    return tmpl.replace("{AGENT}", re.sub(r"[^A-Za-z0-9]", "_", agent).upper())


def _lines(path: str) -> list:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().splitlines()
    except OSError:
        return []


def _is(line: str, var: str) -> bool:
    return re.match(r"^\s*(?:export\s+)?%s=" % re.escape(var), line) is not None


def _write(path: str, lines: list) -> None:
    d = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(prefix=".aia-key-", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + ("\n" if lines else ""))
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _fingerprint(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()[:6]


def set_key(agent: str, stdin: bool) -> int:
    path, tmpl = _setup()
    if not path:
        print('aia key: no "deepseek": {"key_file": ...} in the user config — say where the tokens live', file=sys.stderr)
        return 2
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,60}", agent):
        print("aia key: %r is not an agent name" % agent, file=sys.stderr)
        return 2
    if stdin or not sys.stdin.isatty():
        key = sys.stdin.readline().strip()
    else:
        key = getpass.getpass("token for %s (hidden): " % agent).strip()
    if not key or re.search(r"\s", key):
        print("aia key: empty or malformed token - nothing saved", file=sys.stderr)
        return 1
    var = var_of(agent, tmpl)
    lines = _lines(path)
    new = "%s=%s" % (var, key)
    out, hit = [], False
    for ln in lines:
        if _is(ln, var):
            if not hit:
                out.append(new)
            hit = True
        else:
            out.append(ln)
    if not hit:
        out.append(new)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    _write(path, out)
    print("aia key: %s %s in %s as %s (fingerprint %s)" % (agent, "replaced" if hit else "saved", path, var, _fingerprint(key)))
    return 0


def rm_key(agent: str) -> int:
    path, tmpl = _setup()
    var = var_of(agent, tmpl)
    lines = _lines(path)
    out = [ln for ln in lines if not _is(ln, var)]
    if len(out) == len(lines):
        print("aia key: %s has no token in %s" % (agent, path))
        return 1
    _write(path, out)
    print("aia key: %s removed (%s)" % (agent, var))
    return 0


def ls(names: list) -> int:
    path, tmpl = _setup()
    cfg = config.load()
    if not names:
        from . import state
        rd = state.state_dir("recipes")
        have = [f[:-5] for f in os.listdir(rd) if f.endswith(".json")] if os.path.isdir(rd) else []
        names = sorted(set(list((cfg.get("agents") or {}).keys()) + have))
    seen = {}
    for n in names:
        key = deepseek._from_file(path, var_of(n, tmpl)) if path else ""
        fp = _fingerprint(key) if key else ""
        shared = [m for m, f in seen.items() if fp and f == fp]
        seen[n] = fp
        print("%-28s %-34s %s%s" % (n, var_of(n, tmpl), "fingerprint " + fp if fp else "no token", "  (same token as %s)" % ", ".join(shared) if shared else ""))
    return 0


def main(argv: list) -> int:
    cmd, rest = (argv[0], argv[1:]) if argv else ("", [])
    if cmd == "set" and rest and rest[0] != "--stdin":
        return set_key(rest[0], "--stdin" in rest[1:])
    if cmd == "rm" and len(rest) == 1:
        return rm_key(rest[0])
    if cmd == "ls":
        return ls(rest)
    if cmd == "path":
        p, t = _setup()
        print("%s  %s" % (p or "(not configured)", t))
        return 0
    print(__doc__.strip(), file=sys.stderr)
    return 2
