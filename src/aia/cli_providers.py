"""aia providers — the provider folder and its reported limits.

  aia providers init <provider> [--proxy URL] [--tz ZONE]   create the provider folder
      (`~/.config/providers/<provider>/`, 700) with its own `claude/` (CLAUDE_CONFIG_DIR, 700) and optional `proxy`
      and `tz` files; an existing folder is kept, the key file is never written or read here (put the key in `key`)
  aia providers limits <provider>   the context limits a provider reports (`<base>/v1/models`, `limit.context`) next to
      the hand-written ceilings of its profile (`aia.max_context`). Read-only: nothing is written, the profile is edited
      by hand.
  aia providers resolve <provider> [--agent ROLE] [--shell [--with-key]] [--json]   what `claude-<provider>` runs with
      (provider_spec: config object, family defaults, <PROVIDER>_* env, provider folder); `--shell` prints `spec_<field>=`
      assignments for bin/claude-compat, `--with-key` adds `spec_key=` (for that launcher's own process, never for a person)
  aia providers login --provider <alias> | setup-token --provider <alias> | auth-status --provider <alias>
      run the named Claude CLI sign-in command (`auth login` / `setup-token` / `auth status`) of a provider from the
      config `providers` list: the alias is checked against that list (`sub`, `go-b`, …) and its launcher is called with
      the same environment (so `BROWSER=...` reaches the CLI). An unknown alias is refused with the list of known ones.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import urllib.request
from typing import Callable, Optional, Tuple

from . import config, launch, provider_dir, provider_spec, providers, tiers

_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def init(provider: str, proxy: str = "", tz: str = "") -> int:
    """Create the provider folder (700) with its own `claude/` dir and optional `proxy`/`tz` files; existing files stay."""
    if not _NAME.match(provider or ""):
        print("aia providers: provider %r: letters, digits, dots, dashes and underscores only" % provider, file=sys.stderr)
        return 2
    folder = providers.provider_folder(provider)
    claude_dir = os.path.join(folder, "claude")
    try:
        for d in (folder, claude_dir):
            os.makedirs(d, mode=0o700, exist_ok=True)
            os.chmod(d, 0o700)
        for name, value in (("proxy", proxy), ("tz", tz)):
            if not value:
                continue
            p = os.path.join(folder, name)
            if not os.path.exists(p):
                with open(p, "w", encoding="utf-8") as f:
                    f.write(value.strip() + "\n")
        key_file = os.path.join(folder, "key")
        if not os.path.exists(key_file):
            fd = os.open(key_file, os.O_WRONLY | os.O_CREAT, 0o600)
            os.close(fd)
        os.chmod(key_file, 0o600)
        provider_dir.prepare(claude_dir)
    except OSError as e:
        print("aia providers: %s: %s" % (folder, e.strerror or e), file=sys.stderr)
        return 1
    print("provider %s: %s" % (provider, folder))
    print("  claude/  %s (own fresh CLAUDE_CONFIG_DIR: shared links, sanitized settings, fresh .claude.json)" % claude_dir)
    print("  key      %s (empty stub, mode 600; paste the key as the whole file; unused for an OAuth subscription)"
          % os.path.join(folder, "key"))
    print("  proxy    %s" % (providers.provider_value(provider, "proxy") or "not set"))
    print("  tz       %s" % (providers.provider_value(provider, "tz") or "not set"))
    return 0


def models_url(program: str, profile: dict) -> str:
    """`aia.models_url` of the profile, else the base address without its `/anthropic` or `/v1` tail + `/v1/models`
    (Go: …/inference/go/anthropic -> …/inference/go/v1/models)."""
    block = launch.aia_of(program, profile)
    if block.get("models_url"):
        return str(block["models_url"])
    base = str((profile.get("env") or {}).get("ANTHROPIC_BASE_URL") or "").rstrip("/")
    while base.endswith(("/v1", "/anthropic")):
        base = base[:base.rindex("/")]
    return "" if not base else base + "/v1/models"


def _key(profile: dict) -> str:
    helper = profile.get("apiKeyHelper")
    if not helper:
        return ""
    try:
        return subprocess.run(str(helper), shell=True, capture_output=True, text=True, timeout=20).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def fetch(url: str, key: str) -> Tuple[Optional[dict], Optional[str]]:
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + key} if key else {})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read().decode("utf-8")), None
    except (OSError, ValueError) as e:
        return None, str(e)


def resolve(argv: list, cfg: Optional[dict] = None) -> int:
    provider, role, shell, with_key, as_json = "", "", False, False, False
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("--agent", "-n", "--name") and i + 1 < len(argv):
            role = argv[i + 1]
            i += 2
            continue
        if a == "--shell":
            shell = True
        elif a == "--with-key":
            with_key = True
        elif a == "--json":
            as_json = True
        elif a.startswith("-") or provider:
            print(__doc__, file=sys.stderr)
            return 2
        else:
            provider = a
        i += 1
    if not provider or (with_key and not shell):
        print(__doc__, file=sys.stderr)
        return 2
    cfg = cfg if cfg is not None else config.load()
    sp = provider_spec.spec(cfg, provider, role)
    if shell:
        key = provider_spec.key_of(cfg, provider, role)[0] if with_key else None
        print(provider_spec.shell_assignments(sp, key))
    elif as_json:
        print(json.dumps(sp, indent=2, ensure_ascii=False))
    else:
        for f in provider_spec.FIELDS:
            print("%s: %s" % (f, sp[f]))
    return 0


def main(argv: list, cfg: Optional[dict] = None, fetch: Callable = fetch) -> int:
    if argv[:1] == ["resolve"]:
        return resolve(argv[1:], cfg)
    if argv[:1] == ["init"]:
        provider, proxy, tz = "", "", ""
        i = 1
        while i < len(argv):
            a = argv[i]
            if a in ("--proxy", "--tz"):
                if i + 1 >= len(argv):
                    print(__doc__, file=sys.stderr)
                    return 2
                if a == "--proxy":
                    proxy = argv[i + 1]
                else:
                    tz = argv[i + 1]
                i += 2
            elif a.startswith("-") or provider:
                print(__doc__, file=sys.stderr)
                return 2
            else:
                provider = a
                i += 1
        if not provider:
            print(__doc__, file=sys.stderr)
            return 2
        return init(provider, proxy, tz)
    if argv[:1] and argv[0] in ("login", "setup-token", "auth-status"):
        cmd, rest = argv[0], argv[1:]
        alias = None
        i = 0
        while i < len(rest):
            a = rest[i]
            if a == "--provider":
                if i + 1 >= len(rest):
                    print(__doc__, file=sys.stderr)
                    return 2
                alias = rest[i + 1]
                i += 2
            elif a.startswith("-") or alias:
                print(__doc__, file=sys.stderr)
                return 2
            else:
                alias = a
                i += 1
        if not alias:
            print(__doc__, file=sys.stderr)
            return 2
        cfg = cfg or config.load()
        launcher = providers.resolve(cfg, alias)
        if launcher is None:
            print(providers.unknown(cfg, alias), file=sys.stderr)
            return 2
        args = {"login": ["auth", "login"], "setup-token": ["setup-token"], "auth-status": ["auth", "status"]}[cmd]
        print("aia providers: provider %s → %s %s" % (alias, launcher, " ".join(args)))
        sys.stdout.flush()
        try:
            return subprocess.call([launcher] + args)
        except OSError as e:
            print("aia providers: cannot run %s: %s" % (launcher, e), file=sys.stderr)
            return 127
    if len(argv) != 2 or argv[0] != "limits":
        print(__doc__, file=sys.stderr)
        return 2
    cfg = cfg or config.load()
    alias = argv[1]
    program = providers.resolve(cfg, alias) or ("claude-" + alias)
    profile = providers.profile_for(program, cfg)
    if not profile or program == "claude":
        print("aia providers: no profile for %r (%s)" % (alias, program), file=sys.stderr)
        return 2
    url = models_url(program, profile)
    if not url:
        print("aia providers: the profile of %s has no ANTHROPIC_BASE_URL" % alias, file=sys.stderr)
        return 2
    data, err = fetch(url, _key(profile))
    if err or not isinstance(data, dict):
        print("aia providers: %s: %s" % (url, err or "not a JSON object"), file=sys.stderr)
        return 1
    block = launch.aia_of(program, profile)
    mine = dict(block.get("max_context") or {}) if isinstance(block.get("max_context"), dict) else {}
    print("%s (%s)\n%-34s %-10s %-10s %s" % (alias, url, "model", "reported", "profile", ""))
    seen = set()
    for m in data.get("data") or []:
        mid = str((m or {}).get("id") or "")
        ctx = ((m or {}).get("limit") or {}).get("context")
        if not mid or ctx is None:
            continue
        seen.add(mid)
        have = mine.get(mid)
        try:
            same = int(have) == int(ctx)
        except (TypeError, ValueError):
            same = False
        state = "missing" if have is None else "same" if same else "differs"
        print("%-34s %-10s %-10s %s" % (mid, ctx, "-" if have is None else have, state))
    for mid, have in mine.items():
        if mid not in seen:
            print("%-34s %-10s %-10s %s" % (mid, "-", have, "not reported"))
    print("ceilings are read from ~/.claude/providers/%s.aia.json first, then the aia block of the profile; keep them in "
          "the file — a wrapper passes the profile itself on, with any block in it" % program[len("claude-"):]
          if program.startswith("claude-") else "")
    return 0
