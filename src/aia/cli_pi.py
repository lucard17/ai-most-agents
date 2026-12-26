"""aia pi — pi roles (docs/pi.md).

  aia pi serve <role>            the supervisor of one pi role (run by the unit aia-pi@<role>.service)
  aia pi ls [--json]             pi roles: supervisor alive, status, context, model
  aia pi show <role> [--json]    the role's wake-list entry, launch line (no key), state file
  aia pi compact <role> [focus]  ask the supervisor to compact the role's conversation (RPC compact, when idle)
  aia pi models [--write]        pi's models.json as generated from our providers (no key); --write puts it in pi's dir
"""
from __future__ import annotations

import json
import shlex
import sys

from . import cliargs, config, pi


def _row(cfg: dict, name: str, r: dict) -> dict:
    st = pi.serving(name)
    info = pi.session_info(cfg, name)
    return {"role": name, "serving": bool(st), "status": pi.status(cfg, name)[0], "provider": r.get("provider") or "",
            "model": info.get("model") or r.get("model") or "", "context": (st or {}).get("context") or {},
            "restarts": info.get("restarts", 0), "session_id": pi.session_id(name)}


def main(argv: list) -> int:
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__.strip(), file=sys.stderr)
        return 0 if argv else 2
    cmd, rest = argv[0], argv[1:]
    cfg = config.load()
    if cmd == "serve":
        if len(rest) != 1:
            return cliargs.fail("usage: aia pi serve <role>")
        from . import pi_serve
        return pi_serve.serve(cfg, rest[0])
    if cmd == "ls":
        rows = [_row(cfg, n, r) for n, r in sorted(pi.roles(cfg).items())]
        if "--json" in rest:
            print(json.dumps(rows, indent=1))
            return 0
        for x in rows:
            ctx = x["context"]
            print("%-20s %-8s %-9s %s %s" % (x["role"], "serving" if x["serving"] else "stopped", x["status"],
                                             x["model"] or "?", ("%s%%" % ctx["percent"]) if ctx.get("percent") is not None else ""))
        return 0
    if cmd == "show":
        if len(rest) < 1 or rest[0] not in pi.roles(cfg):
            return cliargs.fail("aia pi show: %r is not a pi role" % (rest[0] if rest else ""), 1)
        name = rest[0]
        r = pi.role(cfg, name)
        out = {"role": name, "entry": r, "launch": pi.launch_argv(cfg, name), "agent_dir": pi.agent_dir(cfg),
               "state": pi.read_state(name)}
        if "--json" in rest:
            print(json.dumps(out, indent=1))
        else:
            print("role %s: cwd %s, provider %s, model %s, home %s" % (name, r["cwd"] or "?", r["provider"] or "?",
                                                                      r["model"] or "?", r["home"] or "?"))
            print("launch: " + " ".join(shlex.quote(a) for a in out["launch"]))
            print("state: " + json.dumps(out["state"]))
        return 0
    if cmd == "compact":
        if not rest or rest[0] not in pi.roles(cfg):
            return cliargs.fail("usage: aia pi compact <role> [focus]", 2)
        from . import pi_serve
        ok, text = pi_serve.request_compact(cfg, rest[0], " ".join(rest[1:]))
        print(text)
        return 0 if ok else 1
    if cmd == "models":
        wanted = [(r["provider"], r.get("model") or "") for _n, r in sorted(pi.roles(cfg).items()) if r.get("provider")]
        if "--write" in rest:
            print(pi.write_models(cfg))
        else:
            print(json.dumps(pi.models_json(cfg, wanted), indent=1))
        return 0
    return cliargs.fail("aia pi: unknown command %r\n%s" % (cmd, __doc__.strip()), 2)
