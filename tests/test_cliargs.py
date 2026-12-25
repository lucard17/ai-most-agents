"""cliargs — the flag scanner shared by the cli_* modules, and the swallowed-flag cases it closed."""
import contextlib
import io
import unittest
from unittest import mock

from aia import cli_forget, cli_pack, cli_providers, cliargs


def run(fn, *a):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = fn(*a)
    return rc, out.getvalue(), err.getvalue()


class ScanTest(unittest.TestCase):
    def test_flags_values_positionals(self):
        o, p = cliargs.scan(["x", "--dry", "--out", "d", "--m", "a", "--m", "b"], flags=("--dry",), values=("--out",),
                            repeat=("--m",))
        self.assertEqual((o["--dry"], o["--out"], o["--m"], p), (True, "d", ["a", "b"], ["x"]))

    def test_defaults(self):
        o, p = cliargs.scan([], flags=("--dry",), values=("--out",))
        self.assertEqual((o["--dry"], o["--out"], p), (False, None, []))

    def test_missing_value(self):
        for argv in (["--out"], ["--out", "--dry"]):
            with self.assertRaises(cliargs.Bad) as c:
                cliargs.scan(argv, flags=("--dry",), values=("--out",))
            self.assertEqual((c.exception.kind, c.exception.token), ("missing", "--out"))

    def test_unknown_and_extra(self):
        with self.assertRaises(cliargs.Bad) as c:
            cliargs.scan(["--zz"])
        self.assertEqual(c.exception.kind, "unknown")
        with self.assertRaises(cliargs.Bad) as c:
            cliargs.scan(["a", "b"], max_pos=1)
        self.assertEqual((c.exception.kind, c.exception.token), ("extra", "b"))

    def test_alias(self):
        o, _ = cliargs.scan(["-n", "r"], values=("--agent",), aliases={"-n": "--agent"})
        self.assertEqual(o["--agent"], "r")

    def test_fail_and_say(self):
        self.assertEqual(run(cliargs.fail, "boom", 3), (3, "", "boom\n"))
        self.assertEqual(run(cliargs.say, "hi"), (None, "hi\n", ""))


class SwallowedFlagTest(unittest.TestCase):
    """A flag must never become the value of the flag before it (`--match --dry` made a dry run real)."""

    def test_forget_match_then_flag(self):
        self.assertEqual(run(cli_forget.main, ["--match", "--dry"]), (2, "", "aia forget: --match needs a glob\n"))

    def test_pack_out_then_flag_is_usage(self):
        with mock.patch.object(cli_pack, "build", side_effect=AssertionError("must not build")):
            rc, _, err = run(cli_pack.main, ["--out", "--check", "zz"])
        self.assertEqual(rc, 2)
        self.assertIn("aia pack", err)

    def test_providers_init_proxy_then_flag_writes_nothing(self):
        with mock.patch.object(cli_providers, "init", side_effect=AssertionError("must not create")):
            rc, _, err = run(cli_providers.main, ["init", "--proxy", "--tz", "x"])
        self.assertEqual(rc, 2)
        self.assertIn("aia providers", err)

    def test_providers_resolve_agent_then_flag(self):
        rc, _, err = run(cli_providers.resolve, ["zz", "--agent", "--json"], {})
        self.assertEqual(rc, 2)


if __name__ == "__main__":
    unittest.main()
