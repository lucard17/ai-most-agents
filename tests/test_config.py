"""config loading: a broken file and a wrong-typed override are loud, never fatal."""

from __future__ import annotations

import io
import os
import unittest
from contextlib import redirect_stderr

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


if __name__ == "__main__":
    unittest.main()
