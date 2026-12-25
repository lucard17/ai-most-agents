"""config loading: a broken file and a wrong-typed override are loud, never fatal."""

from __future__ import annotations

import io
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout

from helpers import Isolated

from aia import config


class Load(Isolated):
    def _write(self, text):
        os.makedirs(config.config_home(), exist_ok=True)
        with open(os.path.join(config.config_home(), "config.json"), "w", encoding="utf-8") as f:
            f.write(text)

    def _load(self):
        err = io.StringIO()
        with redirect_stderr(err):
            cfg = config.load(self.tmp)
        return cfg, err.getvalue()

    def test_syntax_error_is_reported_and_defaults_stay(self):
        self._write('{"providers": {"a": "b"},, }')
        cfg, err = self._load()
        self.assertEqual(cfg["compact"]["poll"], 3)
        self.assertEqual(len(err.strip().splitlines()), 1)
        self.assertIn("config.json", err)
        self.assertIn("line 1", err)
        self.assertNotIn('"a"', err)
        self.assertEqual(len(cfg["_errors"]), 1)

    def test_wrong_type_over_a_dict_default_keeps_the_default(self):
        self._write('{"compact": null, "idle": {"pct": 50}}')
        cfg, _ = self._load()
        self.assertEqual(cfg["compact"]["poll"], 3)
        self.assertEqual(cfg["idle"]["pct"], 50)
        self.assertEqual(len(cfg["_errors"]), 1)
        self.assertIn("compact", cfg["_errors"][0])

    def test_clean_config_has_no_errors(self):
        self._write('{"idle": {"pct": 50}}')
        cfg, err = self._load()
        self.assertEqual(cfg["_errors"], [])
        self.assertEqual(err, "")


    def test_wrong_type_of_a_scalar_keeps_the_default(self):
        self._write('{"compact": {"poll": "fast", "ttl": true, "delay": 2.5}, "idle": {"compact_tokens": null}}')
        cfg, _ = self._load()
        self.assertEqual(cfg["compact"]["poll"], 3)
        self.assertEqual(cfg["compact"]["ttl"], 900)       # true is not an integer
        self.assertEqual(cfg["compact"]["delay"], 2.5)     # a float where a number is allowed
        self.assertIsNone(cfg["idle"]["compact_tokens"])   # null where `int?`
        self.assertEqual(len(cfg["_errors"]), 2)
        self.assertTrue(any("compact.poll" in e and "config.json" in e for e in cfg["_errors"]))

    def test_a_float_of_an_integer_key_is_kept(self):          # seconds written as 0.5 must not fall back to 600
        self._write('{"compact": {"codex_compact_timeout": 0.5, "poll": 0.02}}')
        cfg, _ = self._load()
        self.assertEqual(cfg["compact"]["codex_compact_timeout"], 0.5)
        self.assertEqual(cfg["compact"]["poll"], 0.02)
        self.assertEqual(cfg["_errors"], [])

    def test_unknown_top_level_key_warns_but_provider_objects_do_not(self):
        self._write('{"compct": {"poll": 1}, "providers": {"mine": "claude-mine"}, "mine": {}, '
                    '"go-x": {"preset": "go"}, "gw": {"base_url": "http://x"}, "nodes": {}, "_note": "n"}')
        cfg, _ = self._load()
        self.assertEqual(len(cfg["_errors"]), 1, cfg["_errors"])
        self.assertIn("compct", cfg["_errors"][0])


class Schema(unittest.TestCase):
    """SCHEMA and DEFAULTS describe the same keys, with matching types."""

    @staticmethod
    def _paths(d, prefix=""):
        for k, v in d.items():
            p = prefix + k
            if p in config.SCHEMA or not isinstance(v, dict):
                yield p, v
            else:
                yield from Schema._paths(v, p + ".")

    def test_every_default_has_a_schema_line_and_back(self):
        got = dict(self._paths(config.DEFAULTS))
        self.assertEqual(sorted(got), sorted(config.SCHEMA))

    def test_every_default_has_its_declared_type(self):
        for path, value in self._paths(config.DEFAULTS):
            spec, doc = config.SCHEMA[path]
            self.assertTrue(config._type_ok(value, spec), path)
            self.assertTrue(doc.strip(), path)

    def test_the_undeclared_keys_are_declared(self):
        for path in ("compact.codex_compact_timeout", "compact.opencode_compact_timeout",
                     "compact.opencode_wait_timeout", "transcript.archive_db"):
            self.assertIn(path, config.SCHEMA)


class Cli(Load):
    def _run(self, *args):
        from aia import cli_config
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = cli_config.main(list(args))
        return rc, out.getvalue(), err.getvalue()

    def test_check_is_clean_and_exit_0(self):
        self._write('{"idle": {"pct": 50}}')
        rc, out, _ = self._run("check")
        self.assertEqual((rc, out.strip()), (0, "config: ok"))

    def test_check_prints_the_errors_and_exits_1(self):
        self._write('{"compct": {}, "compact": {"poll": "x"}}')
        rc, out, _ = self._run("check")
        self.assertEqual(rc, 1)
        self.assertEqual(len(out.strip().splitlines()), 2)

    def test_show_source_and_a_key(self):
        self._write('{"compact": {"poll": 7}}')
        rc, out, _ = self._run("show", "--source", "compact")
        self.assertEqual(rc, 0)
        self.assertIn("compact.poll = 7  (user)", out)
        self.assertIn("compact.ttl = 900  (default)", out)
        self.assertNotIn("idle.pct", out)

    def test_show_never_prints_a_secret(self):
        self._write('{"go": {"base_url": "http://x", "token": "SECRETVALUE", "key_var": "VARNAME"}, '
                    '"deepseek": {"key_env": "ENVNAME"}}')
        rc, out, _ = self._run("show")
        self.assertEqual(rc, 0)
        self.assertNotIn("SECRETVALUE", out)
        self.assertNotIn("VARNAME", out)
        self.assertNotIn("ENVNAME", out)
        self.assertIn('"token": "(set)"', out)
        self.assertIn('"base_url": "http://x"', out)

    def test_show_unknown_key_and_bad_usage(self):
        self.assertEqual(self._run("show", "nope.nope")[0], 1)
        self.assertEqual(self._run("show", "--bad")[0], 2)
        self.assertEqual(self._run()[0], 2)


if __name__ == "__main__":
    unittest.main()
