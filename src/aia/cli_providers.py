"""aia providers limits <provider> — the context limits a provider reports (`<base>/v1/models`, `limit.context`) next to
the hand-written ceilings of its profile (`aia.max_context`). Read-only: nothing is written, the profile is edited by hand."""

from __future__ import annotations

import json
import subprocess
import sys
import urllib.request
from typing import Callable, Optional, Tuple

from . import config, launch, providers, tiers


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


def main(argv: list, cfg: Optional[dict] = None, fetch: Callable = fetch) -> int:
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
