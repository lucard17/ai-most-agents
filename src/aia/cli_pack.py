"""aia pack — a clean move kit of one agent, to install it on another machine and run it there alone.

  aia pack <agent> [--out <dir>] [--tar] [--check] [--strict]

The kit (a directory, default `./aia-pack-<agent>`; `--tar` also writes `<dir>.tar.gz`):
  role/<agent>.md        the role file (found through `tab.agent_dirs`)
  home/                  the agent's pinned work home, without .git, node_modules, *.sqlite, files over 5 MB
  memory/                `~/.claude/agent-memory/<agent>/`, the same way
  recipe.json            the recipe with placeholders (@HOME@, @CWD@), no session id
  config.template.json   the user config reduced to this agent's launcher and DeepSeek settings (@KEYFILE@)
  launchers/             the launcher scripts the recipe names (this repo's bin/) and claude-capped from PATH
  INSTALL.md             an ordered install checklist and the NAMES of the secrets to provide there
  manifest.json          files with sha256 and sizes, what was skipped and why, scan result, version, UTC time

A deterministic scan (no model) refuses a file whose content or name looks like a secret; the file is skipped and only its
name and the rule are recorded, never the matched text. `--check` prints the plan and writes nothing. A scan skip makes the
exit code 3; the kit is still written unless `--strict` (then nothing is written). Exit 2 — a usage error.
"""

from __future__ import annotations

import fnmatch
import getpass
import hashlib
import io
import json
import os
import re
import shlex
import shutil
import sys
import tarfile
import time
from typing import Dict, List, Optional, Tuple

from . import __version__, config, home, recipe, state, tab

MAX_BYTES = 5 * 1024 * 1024
SKIP_DIRS = ("node_modules", ".git")
SKIP_GLOBS = ("*.sqlite",)

# (rule name, regex) over the file content, line by line where noted
CONTENT_RULES = [
    ("sk-token", re.compile(r"sk-[A-Za-z0-9]{16,}")),
    ("bearer", re.compile(r"Bearer\s+[A-Za-z0-9._-]{16,}")),
    ("assignment", re.compile(r"(?i)(token|secret|password|passwd|api[_-]?key)\s*[:=]\s*[\"']?[A-Za-z0-9._/+=-]{12,}")),
    ("pem", re.compile(r"-----BEGIN [A-Z0-9 ]+-----")),
    ("slack", re.compile(r"xox[bap]-")),
]
BLOB = re.compile(r"[A-Za-z0-9+/=_-]{40,}")
BLOB_LINE = re.compile(r"(?i)key|token|secret")
NAME_RULES = (".env*", "*.pem", "*.key", "id_*", "credentials*")

VAR_RE = re.compile(r"\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*_(?:TOKEN|KEY|SECRET|PASSWORD)\b")
CRED_RE = re.compile(r"[~\w@./-]*(?:credentials[\w.-]*|\.env[\w.-]*|[\w-]+\.pem|[\w-]+\.key|id_(?:rsa|ed25519|ecdsa)\b)")
TEXT_EXT = (".md", ".json")


def scan_name(base: str) -> Optional[str]:
    for g in NAME_RULES:
        if fnmatch.fnmatch(base, g):
            return "name:" + g
    return None


def scan_text(data: bytes) -> Optional[str]:
    """The name of the first rule the content breaks, else None. The matched text is never returned."""
    text = data.decode("utf-8", "replace")
    for name, rx in CONTENT_RULES:
        if rx.search(text):
            return name
    for line in text.splitlines():
        if BLOB_LINE.search(line) and any(_secret_like(m) for m in BLOB.findall(line)):
            return "blob"
    return None


def _secret_like(run: str) -> bool:
    """A long run that looks like a key and not like a hash or a path: letters AND digits; not a hex digest (40/64/128 hex
    characters: git and sha-2 hashes); not a slug or path (several short segments split by - / _)."""
    if not (re.search(r"[A-Za-z]", run) and re.search(r"[0-9]", run)):
        return False
    if re.fullmatch(r"[0-9a-fA-F]+", run) and len(run) in (40, 64, 128):
        return False
    segs = [x for x in re.split(r"[-/_]", run) if x]
    return not (len(segs) >= 3 and max(len(x) for x in segs) <= 16)


class Kit:
    def __init__(self, home_dir: str, user: str):
        self.files: Dict[str, bytes] = {}      # kit path -> content
        self.skipped: List[dict] = []          # {"file", "reason", "rule"?}
        self.refused: List[dict] = []          # scan hits: {"file", "rule"}
        self.notes: List[str] = []
        self.review: List[dict] = []           # {"file", "what"}
        self.home_dir, self.user = home_dir, user
        self.scanned = 0

    def add(self, kitpath: str, data: bytes, label: Optional[str] = None) -> bool:
        label = label or kitpath
        self.scanned += 1
        rule = scan_name(os.path.basename(kitpath)) or scan_text(data)
        if rule:
            self.refused.append({"file": label, "rule": rule})
            return False
        self.files[kitpath] = data
        if kitpath.endswith(TEXT_EXT):
            what = self._machine_marks(data.decode("utf-8", "replace"))
            if what:
                self.review.append({"file": kitpath, "what": what})
        return True

    def _machine_marks(self, text: str) -> List[str]:
        what = []
        if self.home_dir and self.home_dir != "/" and self.home_dir in text:
            what.append("home path")
        if self.user and re.search(r"(?<![A-Za-z0-9_])%s(?![A-Za-z0-9_])" % re.escape(self.user), text):
            what.append("user name")
        return what

    def add_tree(self, src: str, prefix: str) -> None:
        for root, dirs, names in os.walk(src):
            keep = []
            for d in sorted(dirs):
                full = os.path.join(root, d)
                rel = os.path.relpath(full, src)
                if d in SKIP_DIRS:
                    self.skipped.append({"file": prefix + "/" + rel + "/", "reason": "excluded directory"})
                elif os.path.islink(full):
                    self.skipped.append({"file": prefix + "/" + rel, "reason": "symlink"})
                else:
                    keep.append(d)
            dirs[:] = keep
            for n in sorted(names):
                full = os.path.join(root, n)
                kp = prefix + "/" + os.path.relpath(full, src)
                if os.path.islink(full):
                    self.skipped.append({"file": kp, "reason": "symlink"})
                elif any(fnmatch.fnmatch(n, g) for g in SKIP_GLOBS):
                    self.skipped.append({"file": kp, "reason": "excluded file type"})
                elif not os.path.isfile(full) or os.path.getsize(full) > MAX_BYTES:
                    self.skipped.append({"file": kp, "reason": "over 5 MB" if os.path.isfile(full) else "not a regular file"})
                else:
                    try:
                        with open(full, "rb") as f:
                            self.add(kp, f.read())
                    except OSError:
                        self.skipped.append({"file": kp, "reason": "unreadable"})


def _jdump(obj) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, indent=1, sort_keys=False) + "\n").encode()


def _anon(s: str, home_dir: str) -> str:
    if home_dir and home_dir != "/" and (s == home_dir or s.startswith(home_dir + "/")):
        return "@HOME@" + s[len(home_dir):]
    return s.replace(home_dir, "@HOME@") if home_dir and home_dir != "/" else s


def clean_recipe(rec: dict, home_dir: str) -> dict:
    cwd = rec.get("cwd") or ""
    if cwd and (cwd == home_dir or cwd.startswith(home_dir.rstrip("/") + "/")):
        new_cwd = "@HOME@" + cwd[len(home_dir.rstrip("/")):]
    else:
        new_cwd = "@CWD@"
    args = [_anon(str(a), home_dir) for a in rec.get("args") or []]
    out = {"version": rec.get("version", recipe.VERSION), "name": rec.get("name"), "kind": rec.get("kind"),
           "agent": rec.get("agent"), "args": args, "cwd": new_cwd}
    if rec.get("launcher"):
        out["launcher"] = os.path.basename(str(rec["launcher"]))
    argv = [out.get("launcher") or "claude"] + args
    if rec.get("agent"):
        argv += ["--agent", str(rec["agent"])]
    argv += ["-n", str(rec.get("name"))]
    out["command"] = "cd %s && %s" % (new_cwd, " ".join(shlex.quote(a) for a in argv))
    return out


def _raw_user_config() -> dict:
    return config._read(os.path.join(config.config_home(), "config.json"))


def config_template(agent: str, launcher: Optional[str]) -> Tuple[dict, str]:
    """(template, the DeepSeek variable name). Only the agent's launcher entry and the deepseek object."""
    raw = _raw_user_config()
    ds = dict(raw.get("deepseek") or {})
    ds.update(((raw.get("agents") or {}).get(agent) or {}).get("deepseek") or {})
    out: dict = {}
    if launcher:
        for alias, prog in (raw.get("providers") or {}).items():
            if os.path.basename(str(prog)) == launcher:
                out.setdefault("providers", {})[alias] = launcher
    if ds:
        ds.pop("key_file", None)
        ds = {k: v for k, v in ds.items() if k in ("key_var_template", "key_var", "key_env", "model", "subagent_model", "base_url")}
        ds["key_file"] = "@KEYFILE@"
        out["deepseek"] = ds
    from . import cli_key
    var = ds.get("key_var") or ds.get("key_env") or cli_key.var_of(agent, str(ds.get("key_var_template") or cli_key.DEFAULT_TEMPLATE))
    return out, var


def find_launchers(kit: Kit, launcher: Optional[str]) -> List[str]:
    repo_bin = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "bin")
    names = []
    for n in (launcher, "claude-capped"):
        if not n or n in names or n in ("claude",):
            continue
        p = os.path.join(repo_bin, n)
        if not os.path.isfile(p) and n == "claude-capped":
            p = shutil.which(n) or ""
        if p and os.path.isfile(p):
            try:
                with open(p, "rb") as f:
                    if kit.add("launchers/" + n, f.read()):
                        names.append(n)
            except OSError:
                kit.skipped.append({"file": "launchers/" + n, "reason": "unreadable"})
        else:
            kit.notes.append("launcher %s not found (neither in this repo's bin/ nor on PATH)" % n)
    return names


def referenced(kit: Kit) -> Tuple[List[str], List[str]]:
    vars_, creds = set(), set()
    for kp, data in kit.files.items():
        if not (kp.startswith(("role/", "home/", "memory/")) and kp.endswith((".md", ".json", ".txt", ".sh", ".env.example", ".yml", ".yaml", ".py"))):
            continue
        text = data.decode("utf-8", "replace")
        vars_.update(VAR_RE.findall(text))
        creds.update(m for m in CRED_RE.findall(text) if len(m) > 3)
    return sorted(vars_), sorted(creds)


def install_md(agent: str, kit: Kit, var: str, launchers: List[str], has: Dict[str, bool]) -> str:
    vars_, creds = referenced(kit)
    L = ["# Install the move kit of `%s`" % agent, "",
         "Placeholders in the kit: `@HOME@` (the home directory of the user on the new machine), `@CWD@` (the launch directory "
         "you choose), `@KEYFILE@` (the key file you choose, mode 600). Check `manifest.json` (`paths_to_review`) before use.", "",
         "1. Create the user that will run the agent and enable its user services to outlive logins: `loginctl enable-linger <user>`.",
         "2. Install Claude Code for that user.",
         "3. Install the plugin: `claude plugin marketplace add lucard17/ai-most-agents` and "
         "`claude plugin install ai-most-agents@ai-most-agents`; put `bin/aia` of that repo on PATH.",
         "4. Put the launchers on PATH (`~/.local/bin`, executable): %s." % (", ".join("`launchers/%s`" % n for n in launchers) or "none in this kit")]
    n = 5
    if "config.template.json" in kit.files:
        L.append("%d. Merge `config.template.json` into `~/.config/ai-most-agents/config.json`; replace `@KEYFILE@` with the key file path." % n)
        n += 1
    L.append("%d. Write the token on THAT machine: `aia key set %s` (hidden prompt; the token never travels in the kit)." % (n, agent))
    n += 1
    if has["role"]:
        L.append("%d. Restore the role: copy `role/%s.md` to `~/.claude/agents/%s.md`." % (n, agent, agent))
        n += 1
    if has["home"]:
        L.append("%d. Restore the work home: copy `home/` to a directory of your choice, then pin it from the agent's first session (`aia home set <dir>`)." % n)
        n += 1
    if has["memory"]:
        L.append("%d. Restore the memory: copy `memory/` to `~/.claude/agent-memory/%s/`." % (n, agent))
        n += 1
    if has["recipe"]:
        L.append("%d. Read `recipe.json`: replace `@HOME@` and `@CWD@`; start the agent from that directory (it has no session id, so the "
                 "conversation starts fresh and reads its home)." % n)
        n += 1
    L.append("%d. Start it: `aia up %s`." % (n, agent))
    L += ["", "## Secrets and access you must provide there", "",
          "Names only; no value is in this kit.", "",
          "- The agent's DeepSeek token, variable `%s` in the key file (`aia key set %s`)." % (var, agent)]
    for v in vars_:
        if v != var:
            L.append("- Environment variable `%s` (named in the role or home files)." % v)
    for c in creds:
        L.append("- Credential file `%s` (named in the role or home files)." % c)
    if kit.refused:
        L.append("- Files the secret scan refused (see `manifest.json`, `scan`): what they held must be provided there by hand.")
    return "\n".join(L) + "\n"


def build(agent: str) -> Tuple[Kit, dict]:
    cfg = config.load()
    home_dir = os.path.expanduser("~")
    try:
        user = getpass.getuser()
    except Exception:
        user = ""
    kit = Kit(home_dir, user)
    has = {"role": False, "home": False, "memory": False, "recipe": False}
    rf = tab.role_file(cfg, agent)
    if rf:
        with open(rf, "rb") as f:
            has["role"] = kit.add("role/%s.md" % agent, f.read())
    else:
        kit.notes.append("no role file for %s in the agent dirs; role skipped" % agent)
    rec = recipe.read(agent)
    launcher = None
    if rec:
        clean = clean_recipe(rec, home_dir)
        launcher = clean.get("launcher")
        has["recipe"] = kit.add("recipe.json", _jdump(clean))
        hd = home.home_of(cfg, rec.get("session_id") or "") if rec.get("session_id") else None
        if not (hd and os.path.isdir(hd)):
            # no pin: the work home is the session's own directory when it holds a context.md (a role living in its folder)
            cwd = rec.get("cwd") or ""
            for cand in (cwd, os.path.join(cwd, "temp", agent), os.path.join(cwd, ".work", agent)):
                if cwd and os.path.isfile(os.path.join(cand, "context.md")):
                    hd = cand
                    break
        if hd and os.path.isdir(hd):
            before = len(kit.files)
            kit.add_tree(hd, "home")
            has["home"] = len(kit.files) > before
        else:
            kit.notes.append("no pinned work home for the recipe's session; home skipped")
    else:
        kit.notes.append("no recipe for %s; recipe and home skipped" % agent)
    mem = os.path.join(home_dir, ".claude", "agent-memory", agent)
    if os.path.isdir(mem):
        before = len(kit.files)
        kit.add_tree(mem, "memory")
        has["memory"] = len(kit.files) > before
    else:
        kit.notes.append("no agent memory directory; memory skipped")
    tmpl, var = config_template(agent, launcher)
    if tmpl:
        kit.add("config.template.json", _jdump(tmpl))
    else:
        kit.notes.append("the user config has nothing for this agent; config.template.json skipped")
    launchers = find_launchers(kit, launcher)
    kit.files["INSTALL.md"] = install_md(agent, kit, var, launchers, has).encode()
    return kit, has


def manifest(agent: str, kit: Kit) -> bytes:
    files = [{"path": p, "sha256": hashlib.sha256(d).hexdigest(), "size": len(d)} for p, d in sorted(kit.files.items())]
    m = {"agent": agent, "aia_version": __version__,
         "created_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(state.now())),
         "files": files, "skipped": kit.skipped + [dict(r, reason="secret scan") for r in kit.refused],
         "scan": {"scanned": kit.scanned, "refused": kit.refused, "ok": not kit.refused},
         "paths_to_review": kit.review, "notes": kit.notes}
    return _jdump(m)


def write(out: str, kit: Kit, man: bytes) -> None:
    for p, d in list(kit.files.items()) + [("manifest.json", man)]:
        dest = os.path.join(out, p)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "wb") as f:
            f.write(d)
        if p.startswith("launchers/"):
            os.chmod(dest, 0o755)


def write_tar(out: str, kit: Kit, man: bytes) -> str:
    path = out.rstrip("/") + ".tar.gz"
    base = os.path.basename(out.rstrip("/"))
    with tarfile.open(path, "w:gz") as t:
        for p, d in sorted(list(kit.files.items()) + [("manifest.json", man)]):
            ti = tarfile.TarInfo(base + "/" + p)
            ti.size, ti.mtime = len(d), int(state.now())
            ti.mode = 0o755 if p.startswith("launchers/") else 0o644
            t.addfile(ti, io.BytesIO(d))
    return path


def print_plan(kit: Kit, out) -> None:
    for p in sorted(kit.files):
        print("include %s" % p, file=out)
    for s in kit.skipped:
        print("skip    %s (%s)" % (s["file"], s["reason"]), file=out)
    for r in kit.refused:
        print("REFUSED %s (rule %s)" % (r["file"], r["rule"]), file=out)
    for r in kit.review:
        print("review  %s (%s)" % (r["file"], ", ".join(r["what"])), file=out)
    for n in kit.notes:
        print("note    %s" % n, file=out)


def main(argv: List[str]) -> int:
    agent, out, check, strict, tar = None, None, False, False, False
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--out" and i + 1 < len(argv):
            out = argv[i + 1]
            i += 1
        elif a == "--check":
            check = True
        elif a == "--strict":
            strict = True
        elif a == "--tar":
            tar = True
        elif a.startswith("-") or agent:
            print(__doc__.strip().split("\n\n")[0], file=sys.stderr)
            return 2
        else:
            agent = a
        i += 1
    if not agent or not recipe.NAME_OK.match(agent):
        print(__doc__.strip().split("\n\n")[0], file=sys.stderr)
        return 2
    kit, _ = build(agent)
    rc = 3 if kit.refused else 0
    man = manifest(agent, kit)
    if check:
        print_plan(kit, sys.stdout)
        return rc
    if strict and kit.refused:
        print_plan(kit, sys.stderr)
        print("aia pack: --strict and the scan refused %d file(s); nothing written" % len(kit.refused), file=sys.stderr)
        return rc
    out = os.path.abspath(out or "aia-pack-%s" % agent)
    if os.path.exists(out) and os.listdir(out):
        print("aia pack: %s exists and is not empty" % out, file=sys.stderr)
        return 2
    write(out, kit, man)
    print_plan(kit, sys.stdout)
    print("kit written: %s (%d files)" % (out, len(kit.files) + 1))
    if tar:
        print("archive: %s" % write_tar(out, kit, man))
    return rc
