"""wakelist — the wake list parsed in one place: one parse, one path rule."""

from __future__ import annotations

import os
from unittest import mock

from helpers import Isolated

from aia import config, mcode, codex, opencode, wakelist

LIST = """\
[[entry]]
name = "cl-role"
relaunch = "on"

[[entry]]
name = "mc-role"
adapter = "mcode"
args = ["--cwd", "/x", 7]

[[entry]]
name = "cl-role"
adapter = "codex"

[[entry]]
adapter = "codex"
"""


class T(Isolated):
    def setUp(self):
        super().setUp()
        self.cfg = config.load()

    def test_path_rule_env_then_config_then_default(self):
        self.assertEqual(wakelist.path(self.cfg, "codex"), os.environ["AIA_CODEX_WAKE_LIST"])
        with mock.patch.dict(os.environ):
            os.environ.pop("AIA_CODEX_WAKE_LIST")
            cfg = dict(self.cfg, codex={"wake_list": "/etc/w.list"})
            self.assertEqual(wakelist.path(cfg, "codex"), "/etc/w.list")
            cfg = dict(self.cfg, codex={})
            self.assertTrue(wakelist.path(cfg, "codex").endswith(".config/aimost/wake.list"))

    def test_adapters_use_the_same_path_rule(self):
        for mod, h in ((mcode, "mcode"), (codex, "codex"), (opencode, "opencode")):
            self.assertEqual(mod.wake_list_path(self.cfg), wakelist.path(self.cfg, h))

    def test_one_parse_of_every_entry(self):
        self.write(os.environ["AIA_MCODE_WAKE_LIST"], LIST)
        es = wakelist.entries(self.cfg, "mcode")
        self.assertEqual([(e.name, e.harness) for e in es],
                         [("cl-role", "claude"), ("mc-role", "mcode"), ("cl-role", "codex")])
        self.assertEqual(es[1].args, ["--cwd", "/x", "7"])
        self.assertEqual(es[0].relaunch, "on")
        self.assertEqual(wakelist.by_name(self.cfg, "mcode")["cl-role"].harness, "claude")  # the first entry wins

    def test_registry_reads_every_distinct_file(self):
        """A Claude role is found whichever of the files lists it (sleep used to read only the mcode file)."""
        self.write(os.environ["AIA_CODEX_WAKE_LIST"], '[[entry]]\nname = "cl-x"\nrelaunch = "on"\n')
        self.write(os.environ["AIA_MCODE_WAKE_LIST"], '[[entry]]\nname = "mc-y"\nadapter = "mcode"\n')
        names = [e.name for e in wakelist.entries(self.cfg)]
        self.assertEqual(sorted(names), ["cl-x", "mc-y"])
        self.assertEqual(wakelist.by_name(self.cfg)["cl-x"].relaunch, "on")

    def test_missing_or_broken_file_is_empty(self):
        os.unlink(os.environ["AIA_OPENCODE_WAKE_LIST"]) if os.path.exists(os.environ["AIA_OPENCODE_WAKE_LIST"]) else None
        self.assertEqual(wakelist.entries(self.cfg, "opencode"), [])
        self.write(os.environ["AIA_OPENCODE_WAKE_LIST"], "[[entry]\nname = ")
        self.assertEqual(wakelist.entries(self.cfg, "opencode"), [])

    def test_adapter_roles_only_take_their_adapter(self):
        self.write(os.environ["AIA_MCODE_WAKE_LIST"], LIST)
        self.assertEqual(list(mcode.roles(self.cfg)), ["mc-role"])
        self.assertEqual(mcode.roles(self.cfg)["mc-role"]["cwd"], "/x")
