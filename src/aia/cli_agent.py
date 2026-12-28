"""aia agent show <name> [--json] | ls [--json] | check <name> — one read-only view of an agent (docs/agent.md);
aia agent reconcile [--dry-run] [--json] — the scheduled pass (= aia dispatch once);
aia agent report [<name>] [--path | --template | --write FILE|-] — report.md of the agent (docs/agent.md "Report"; no name = this session's agent);
aia agent new|adopt|set|retire|restore — the writing verbs (src/aia/agent_write.py, docs/agent.md): each save is one commit.

`show`: role, harness, recipe, provider/model/window, session settings with their source, home, memory, plugins,
desired state, problems; exit 2 for a name nothing knows. `ls`: every known agent, one row. `check`: the manifest's
problems only (exit 1 when there is an error; warnings alone exit 0)."""

from __future__ import annotations

import json
import sys

from . import agent, cliargs, config, locks


def _v(x) -> str:
    return "-" if x is None or x == "" else str(x)


def render(d: dict) -> str:
    L = ["agent %s" % d["name"]]
    m, r = d["manifest"], d["role"]
    L.append("  manifest   %s" % (m["path"] if m["present"] else "none (all defaults)"))
    L.append("  role       %s%s" % (_v(r.get("path")), "  [manifest role differs: %s]" % r["manifest_role"] if r.get("mismatch") else ""))
    if r.get("realpath") and r["realpath"] != r.get("path"):
        L.append("             -> %s" % r["realpath"])
    for k in ("description", "model"):
        if r.get(k):
            L.append("             %s: %s" % (k, r[k]))
    w = d["harness"]["wake"]
    L.append("  harness    %s%s" % (d["harness"]["name"], "  (wake list: adapter %s, relaunch %s)" % (w["adapter"], _v(w["relaunch"])) if w else ""))
    rec = d["recipe"]
    if rec:
        L.append("  recipe     cwd %s, kind %s, session %s, args %s" % (_v(rec["cwd"]), _v(rec["kind"]), _v(rec["session_id"]),
                                                                       " ".join(rec["args"]) or "-"))
    else:
        L.append("  recipe     none")
    L.append("  live       %s" % ("yes (%s)" % _v(d["live_status"]) if d["live"] else "no"))
    ln = d["launch"]
    L.append("  launch     provider %s, model %s, window %s" % (_v(ln["provider"]), _v(ln["model"]), _v(ln["window"])))
    L.append("  session settings (value, source, own):")
    if d["session"]:
        for k, e in d["session"].items():
            L.append("    %-12s %-24s (%s%s)" % (k, _v(e["value"]), e["source"], "" if e["own"] is None else ", own " + str(e["own"])))
    else:
        L.append("    none (no recipe)")
    if d["agent_layer"]:
        L.append("  agent layer (manifest `session`: the default under the session's own settings):")
        for k, v in d["agent_layer"].items():
            L.append("    %-12s %s" % (k, _v(v)))
    h = d["home"]
    L.append("  home       %s%s" % (_v(h["path"]), "  (context.md present)" if h["context"] else "  (no context.md)" if h["path"] else ""))
    me = d["memory"]
    L.append("  memory     %s (%s)" % (me["path"], "%d files" % me["files"] if me["exists"] else "absent"))
    p = d["plugins"]
    L.append("  plugins    from %s" % p["dir"])
    if p["enabled"] is None:
        L.append("    -")
    for k, v in (p["enabled"] or {}).items():
        L.append("    %-40s %s" % (k, "on" if v else "off"))
    if p["manifest"]:
        L.append("  plugins (manifest): " + ", ".join("%s=%s" % (k, "on" if v else "off") for k, v in p["manifest"].items()))
    eff = {k: e for k, e in (p.get("effective") or {}).items() if e["source"] != "provider" and e["value"] != e["base"]}
    if eff:
        L.append("  plugins (effective differences from the provider, value and source):")
        for k, e in eff.items():
            L.append("    %-40s %-4s (%s)" % (k, "on" if e["value"] else "off", e["source"]))
    L.append("  desired state:")
    for k, e in d["desired"].items():
        L.append("    %-12s %-12s (%s)" % (k, _v(e["value"]), e["source"]))
    L.append("  reconcile: %s" % _v(d.get("reconcile")))
    from . import agent_report
    L.append("  report:    %s" % agent_report.line(d["report"]))
    fb = d.get("fallback") or {}
    L.append("  fallback   %s%s" % (", ".join(fb.get("chain") or []) or "no chain",
                                   " (%s)" % fb["source"] if fb.get("chain") else ""))
    if fb.get("moved"):
        L.append("             moved %s -> %s (%s)" % (fb["moved"]["from"], fb["moved"]["to"], _v(fb["moved"].get("why"))))
    L.append("  problems   %s" % ("none" if not d["problems"] else ""))
    for x in d["problems"]:
        L.append("    - " + x)
    return "\n".join(L)


def _report(argv: list) -> int:
    """`aia agent report`: print report.md (read-only); --path its path; --template a draft (no write); --write FILE|- saves it (one commit)."""
    from . import agent_report, agent_write, recipe
    usage = "usage: aia agent report [<name>] [--path | --template | --write FILE|-]"
    try:
        opts, pos = cliargs.scan(argv, flags=("--path", "--template"), values=("--write",), max_pos=1)
    except cliargs.Bad:
        return cliargs.fail(usage)
    if sum(1 for k in ("--path", "--template", "--write") if opts[k]) > 1:
        return cliargs.fail(usage)
    cfg = config.load()
    name = pos[0] if pos else ""
    if not name:
        from . import cli_recipe
        name = cli_recipe._own_name()
        if not name:
            return cliargs.fail("aia agent report: no <name> and not called from a named Claude Code session\n" + usage)
    if not agent.NAME_OK.match(name):
        return cliargs.fail("aia agent report: %r is not a usable agent name" % name)
    d = agent.view(cfg, name)
    if not d["known"]:
        return cliargs.fail("aia agent: no agent %r (no role file, recipe, manifest or wake-list entry)" % name, 2)
    rep = d["report"]
    if opts["--template"]:
        print(agent_report.template(cfg, name, d["role"].get("description") or d["manifest"].get("description") or "", d["home"]["path"]), end="")
        return 0
    if opts["--write"] is not None:
        try:
            text = sys.stdin.read() if opts["--write"] == "-" else open(opts["--write"], encoding="utf-8").read()
        except OSError as e:
            return cliargs.fail("aia agent report: cannot read %s (%s)" % (opts["--write"], type(e).__name__))
        try:
            r = agent_report.write(cfg, name, text, "cli")
        except agent_write.Refused as e:
            return cliargs.fail("aia agent report: %s" % e, 1)
        except locks.Busy as e:
            return cliargs.fail("aia agent report: busy: %s" % e, 3)
        print("wrote %s" % r["path"])
        return agent_write._report_commit(r["status"], r["text"], name)
    if opts["--path"]:
        if not rep["path"]:
            return cliargs.fail("aia agent report: %r has no agent folder (no report.md place)" % name, 1)
        print(rep["path"])
        return 0
    if not rep["present"]:
        print("no report.md for %s (expected %s); a draft: aia agent report %s --template" % (name, rep["path"] or "in the agent folder", name))
        return 1
    with open(rep["path"], encoding="utf-8") as f:
        print(f.read(), end="")
    return 0


def _ls(cfg: dict, as_json: bool) -> int:
    from . import claude
    live = {r.get("name") for r in claude.live() if not r.get("superseded_in")}
    rows = [r for r in (agent.row(cfg, n, live) for n in agent.names(cfg)) if r]
    if as_json:
        print(json.dumps(rows, ensure_ascii=False, indent=1))
        return 0
    print("%-28s %-9s %-14s %-8s %-8s %-9s %s" % ("name", "harness", "provider", "state", "desired", "manifest", "role"))
    for r in rows:
        print("%-28s %-9s %-14s %-8s %-8s %-9s %s" % (r["name"], r["harness"], _v(r["provider"]), "live" if r["live"] else "stopped",
                                                       _v(r["desired"]), "yes" if r["manifest"] else "no", "yes" if r["role"] else "no"))
    return 0


def main(argv: list) -> int:
    if argv and argv[0] == "reconcile":
        from . import dispatch
        return dispatch.main(["once"] + argv[1:])
    if argv and argv[0] == "report":
        return _report(argv[1:])
    if argv and argv[0] in ("new", "adopt", "set", "retire", "restore"):
        from . import agent_write
        return agent_write.main(argv[0], argv[1:])
    if not argv or argv[0] not in ("show", "ls", "check"):
        return cliargs.fail(__doc__)
    cmd = argv[0]
    try:
        opts, pos = cliargs.scan(argv[1:], flags=("--json",), max_pos=0 if cmd == "ls" else 1)
    except cliargs.Bad:
        return cliargs.fail(__doc__)
    cfg = config.load()
    if cmd == "ls":
        return _ls(cfg, opts["--json"])
    if len(pos) != 1:
        return cliargs.fail(__doc__)
    name = pos[0]
    if cmd == "check":
        _man, problems = agent.load_manifest(cfg, name)
        if not agent.manifest_path(cfg, name):
            print("aia agent: no manifest for %r (valid: all defaults)" % name)
        from . import agent_report, readiness
        problems = problems + agent_report.problems(cfg, name) + readiness.problems(cfg, name)
        for p in problems:
            print(p)
        return 1 if any(p.startswith("error:") for p in problems) else 0
    d = agent.view(cfg, name)
    if not d["known"]:
        return cliargs.fail("aia agent: no agent %r (no role file, recipe, manifest or wake-list entry)" % name, 2)
    print(json.dumps(d, ensure_ascii=False, indent=1) if opts["--json"] else render(d))
    return 0
