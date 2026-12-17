"""`aia identity` — bring an identity wrapper to the contract (ls / check / fix / undo). Every wrapper here is a fake in a
temp directory on a test PATH; nothing real is ever read or written."""

from __future__ import annotations

import io
import json
import os
import stat
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from helpers import SID, Isolated

from aia import identity_tool, providers, recipe

PREFIX = {"protected_launcher_prefixes": ["claude-bot-"]}
SECRET = "TOPSECRET-VALUE-42"
OLD = '#!/bin/bash\nexport GIT_TOKEN=%s\nexport AIA_LAUNCHER=claude-bot-x\nexec claude-capped "$@"\n' % SECRET
NEW = '#!/bin/bash\nexport GIT_TOKEN=%s\nexport AIA_LAUNCHER=claude-bot-x\nexec "${AIA_INNER:-claude-capped}" "$@"\n' % SECRET
GOOD = '#!/bin/sh\nexec "${AIA_INNER:-claude-capped}" "$@"\n'


def cli(*argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = identity_tool.main(list(argv))
    return rc, out.getvalue(), err.getvalue()


class Base(Isolated):
    def setUp(self):
        super().setUp()
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(self.bin)
        self.oldpath = os.environ["PATH"]
        os.environ["PATH"] = self.bin + os.pathsep + self.oldpath
        self.addCleanup(os.environ.__setitem__, "PATH", self.oldpath)
        self.config(PREFIX, user=True)

    def wrapper(self, name, text, mode=0o755):
        p = os.path.join(self.bin, name)
        with open(p, "w") as f:
            f.write(text)
        os.chmod(p, mode)
        return p

    def backups(self, name):
        return sorted(n for n in os.listdir(self.bin) if n.startswith(name + ".aia-bak-"))

    def recipe(self, name, ident, sid):
        recipe._write({"name": name, "session_id": sid, "cwd": self.project, "agent": None, "kind": "interactive",
                       "args": [], "user_set": [], "identity": ident})


class Listing(Base):
    def test_ls_json_names_paths_contract_and_sessions_but_never_contents(self):
        self.wrapper("claude-bot-x", OLD)
        self.wrapper("claude-bot-y", GOOD)
        self.recipe("probe", "claude-bot-x", SID)
        rc, out, err = cli("ls", "--json")
        self.assertEqual(rc, 0, err)
        self.assertNotIn(SECRET, out)
        rows = {r["name"]: r for r in json.loads(out)}
        self.assertEqual(sorted(rows), ["claude-bot-x", "claude-bot-y"])
        self.assertEqual((rows["claude-bot-x"]["ok"], rows["claude-bot-y"]["ok"]), (False, True))
        self.assertEqual(rows["claude-bot-x"]["sessions"], ["probe"])
        self.assertEqual(rows["claude-bot-y"]["sessions"], [])
        self.assertEqual(rows["claude-bot-x"]["path"], os.path.join(self.bin, "claude-bot-x"))
        self.assertEqual(set(rows["claude-bot-x"]), {"name", "path", "ok", "sessions"})

    def test_plain_ls_is_a_readable_table_without_contents(self):
        self.wrapper("claude-bot-x", OLD)
        rc, out, _ = cli("ls")
        self.assertEqual(rc, 0)
        self.assertIn("claude-bot-x", out)
        self.assertNotIn(SECRET, out)

    def test_ls_with_no_identities_is_empty_not_an_error(self):
        self.assertEqual(cli("ls", "--json")[:2], (0, "[]\n"))


class Check(Base):
    def test_the_contract_met_is_zero(self):
        self.wrapper("claude-bot-x", GOOD)
        rc, out, _ = cli("check", "claude-bot-x")
        self.assertEqual(rc, 0)
        self.assertIn("claude-bot-x", out)

    def test_forms_of_the_contract_that_count(self):
        for i, line in enumerate(['exec "$AIA_INNER" "$@"', 'exec ${AIA_INNER:-claude-capped} "$@"',
                                  'exec "${AIA_INNER-claude}"', 'exec "${AIA_INNER:?}" --x "$@"']):
            n = "claude-bot-f%d" % i
            self.wrapper(n, "#!/bin/sh\n" + line + "\n")
            self.assertEqual(cli("check", n)[0], 0, line)

    def test_a_hard_exec_is_not_met_and_says_what_is_missing(self):
        self.wrapper("claude-bot-x", OLD)
        rc, out, err = cli("check", "claude-bot-x")
        self.assertEqual(rc, 1)
        self.assertIn("AIA_INNER", out + err)
        self.assertNotIn(SECRET, out + err)

    def test_no_exec_at_all_is_not_met(self):
        self.wrapper("claude-bot-x", "#!/bin/sh\necho hi\n")
        self.assertEqual(cli("check", "claude-bot-x")[0], 1)

    def test_an_aia_inner_mention_outside_the_exec_line_does_not_count(self):
        self.wrapper("claude-bot-x", '#!/bin/sh\n# uses AIA_INNER\nexec claude-capped "$@"\n')
        self.assertEqual(cli("check", "claude-bot-x")[0], 1)

    def test_json_answer(self):
        self.wrapper("claude-bot-x", OLD)
        rc, out, _ = cli("check", "claude-bot-x", "--json")
        d = json.loads(out)
        self.assertEqual((rc, d["ok"], d["name"]), (1, False, "claude-bot-x"))
        self.assertTrue(d["missing"])

    def test_only_a_discovered_identity_not_a_path(self):
        self.wrapper("claude-bot-x", GOOD)
        self.wrapper("other", GOOD)
        for bad in ("other", "../bin/claude-bot-x", os.path.join(self.bin, "claude-bot-x"), "nope", ""):
            self.assertEqual(cli("check", bad)[0], 2, bad)

    def test_an_identity_from_the_config_list_that_is_not_on_path_is_refused(self):
        self.config({"identities": ["ghost"]}, user=True)
        rc, _, err = cli("check", "ghost")
        self.assertEqual(rc, 2)
        self.assertIn("not found", err)


class Fix(Base):
    def test_without_yes_it_only_shows_the_diff_and_changes_nothing(self):
        p = self.wrapper("claude-bot-x", OLD)
        rc, out, _ = cli("fix", "claude-bot-x")
        self.assertEqual(rc, 0)
        self.assertIn('-exec claude-capped "$@"', out)
        self.assertIn('+exec "${AIA_INNER:-claude-capped}" "$@"', out)
        self.assertNotIn(SECRET, out)                      # a diff with no context lines shows nothing else of the file
        self.assertEqual(open(p).read(), OLD)
        self.assertEqual(self.backups("claude-bot-x"), [])

    def test_dry_is_the_same_as_no_yes_and_wins_over_yes(self):
        p = self.wrapper("claude-bot-x", OLD)
        self.assertEqual(cli("fix", "claude-bot-x", "--dry", "--yes")[0], 0)
        self.assertEqual(open(p).read(), OLD)

    def test_yes_writes_the_edit_a_private_backup_and_keeps_the_mode(self):
        p = self.wrapper("claude-bot-x", OLD, mode=0o750)
        rc, out, err = cli("fix", "claude-bot-x", "--yes")
        self.assertEqual(rc, 0, err)
        self.assertEqual(open(p).read(), NEW)
        self.assertEqual(stat.S_IMODE(os.stat(p).st_mode), 0o750)
        (b,) = self.backups("claude-bot-x")
        bp = os.path.join(self.bin, b)
        self.assertEqual(open(bp).read(), OLD)
        self.assertEqual(stat.S_IMODE(os.stat(bp).st_mode), 0o600)
        self.assertEqual(cli("check", "claude-bot-x")[0], 0)
        self.assertEqual(sorted(n for n in os.listdir(self.bin) if n.startswith(".")), [])    # no temp file left

    def test_a_backup_is_never_taken_for_an_identity(self):
        self.wrapper("claude-bot-x", OLD)
        cli("fix", "claude-bot-x", "--yes")
        self.assertEqual(providers.identities(self.cfg()), ["claude-bot-x"])

    def cfg(self):
        from aia import config
        return config.load()

    def test_shapes_that_are_recognised(self):
        cases = {
            'exec claude-capped "$@"': 'exec "${AIA_INNER:-claude-capped}" "$@"',
            'exec claude "$@"': 'exec "${AIA_INNER:-claude-capped}" "$@"',
            'exec "claude-capped" --foo "$@"': 'exec "${AIA_INNER:-claude-capped}" --foo "$@"',
            "exec claude-capped": 'exec "${AIA_INNER:-claude-capped}"',
            'exec claude-capped --model x "$@" 2>/dev/null'.replace(" 2>/dev/null", ""): 'exec "${AIA_INNER:-claude-capped}" --model x "$@"',
        }
        for i, (src, dst) in enumerate(cases.items()):
            n = "claude-bot-c%d" % i
            p = self.wrapper(n, "#!/bin/bash\nset -e\n# last\n" + src + "\n\n")
            self.assertEqual(cli("fix", n, "--yes")[0], 0, src)
            self.assertEqual(open(p).read(), "#!/bin/bash\nset -e\n# last\n" + dst + "\n\n", src)

    def test_a_file_without_a_final_newline_stays_so(self):
        p = self.wrapper("claude-bot-x", '#!/bin/sh\nexec claude-capped "$@"')
        self.assertEqual(cli("fix", "claude-bot-x", "--yes")[0], 0)
        self.assertEqual(open(p).read(), '#!/bin/sh\nexec "${AIA_INNER:-claude-capped}" "$@"')

    def test_already_met_is_nothing_to_do(self):
        p = self.wrapper("claude-bot-x", GOOD)
        rc, out, _ = cli("fix", "claude-bot-x", "--yes")
        self.assertEqual(rc, 0)
        self.assertIn("nothing to do", out)
        self.assertEqual(self.backups("claude-bot-x"), [])
        self.assertEqual(open(p).read(), GOOD)

    def test_a_symlink_edits_its_target_and_stays_a_symlink(self):
        real_dir = os.path.join(self.tmp, "real")
        os.makedirs(real_dir)
        real = os.path.join(real_dir, "wrap.sh")
        with open(real, "w") as f:
            f.write(OLD)
        os.chmod(real, 0o755)
        link = os.path.join(self.bin, "claude-bot-x")
        os.symlink(real, link)
        self.assertEqual(cli("fix", "claude-bot-x", "--yes")[0], 0)
        self.assertTrue(os.path.islink(link))
        self.assertEqual(open(real).read(), NEW)
        self.assertEqual([n for n in os.listdir(real_dir) if n.startswith("wrap.sh.aia-bak-")].__len__(), 1)
        self.assertEqual(os.listdir(self.bin), ["claude-bot-x"])

    def test_a_failed_recheck_restores_the_original(self):
        p = self.wrapper("claude-bot-x", OLD, mode=0o750)
        with mock.patch.object(identity_tool, "contract_ok", return_value=False):
            rc, _, err = cli("fix", "claude-bot-x", "--yes")
        self.assertEqual(rc, 1)
        self.assertIn("restored", err)
        self.assertEqual(open(p).read(), OLD)
        self.assertEqual(stat.S_IMODE(os.stat(p).st_mode), 0o750)

    def test_a_failed_write_restores_the_original(self):
        p = self.wrapper("claude-bot-x", OLD)
        real = os.replace
        calls = []

        def flaky(a, b):
            calls.append(b)
            if len(calls) == 1:
                real(a, b)
                raise OSError("disk says no")           # the new file landed, then the step failed
            return real(a, b)
        with mock.patch.object(identity_tool.os, "replace", flaky):
            rc, _, err = cli("fix", "claude-bot-x", "--yes")
        self.assertEqual(rc, 1)
        self.assertEqual(open(p).read(), OLD)

    def test_a_file_that_changed_after_it_was_read_is_refused(self):
        p = self.wrapper("claude-bot-x", OLD)
        orig = identity_tool.make_backup

        def touch_then_backup(path, data):
            with open(path, "a") as f:
                f.write("# someone else\n")
            return orig(path, data)
        with mock.patch.object(identity_tool, "make_backup", touch_then_backup):
            rc, _, err = cli("fix", "claude-bot-x", "--yes")
        self.assertEqual(rc, 1)
        self.assertTrue(open(p).read().endswith("# someone else\n"))
        self.assertNotIn("AIA_INNER", open(p).read())

    def test_no_write_permission_is_refused_with_no_change(self):
        if os.geteuid() == 0:
            self.skipTest("root writes anywhere")
        p = self.wrapper("claude-bot-x", OLD, mode=0o555)
        rc, _, err = cli("fix", "claude-bot-x", "--yes")
        self.assertEqual(rc, 1)
        self.assertIn("write", err)
        self.assertEqual(open(p).read(), OLD)

    def test_a_directory_without_write_permission_is_refused(self):
        if os.geteuid() == 0:
            self.skipTest("root writes anywhere")
        p = self.wrapper("claude-bot-x", OLD)
        os.chmod(self.bin, 0o555)
        self.addCleanup(os.chmod, self.bin, 0o755)
        rc, _, err = cli("fix", "claude-bot-x", "--yes")
        self.assertEqual(rc, 1)
        self.assertEqual(open(p).read(), OLD)


REFUSED = {
    "no exec": "#!/bin/sh\necho hi\n",
    "another program": '#!/bin/sh\nexec node app.js "$@"\n',
    "a variable program": '#!/bin/sh\nexec "$CLAUDE_BIN" "$@"\n',
    "an absolute path": '#!/bin/sh\nexec /usr/local/bin/claude-capped "$@"\n',
    "a command after the exec": '#!/bin/sh\nexec claude-capped "$@"\necho never\n',
    "an indented exec": '#!/bin/sh\nif true; then\n  exec claude-capped "$@"\nfi\n',
    "a line continuation": '#!/bin/sh\nexec claude-capped \\\n  "$@"\n',
    "the line is continued from above": '#!/bin/sh\nFOO=1 \\\nexec claude-capped "$@"\n',
    "a pipe": '#!/bin/sh\nexec claude-capped "$@" | tee log\n',
    "a list": '#!/bin/sh\nexec claude-capped "$@" ; echo x\n',
    "a redirection": '#!/bin/sh\nexec claude-capped "$@" 2>/dev/null\n',
    "a command substitution": '#!/bin/sh\nexec claude-capped "$(pwd)"\n',
    "two execs of claude": '#!/bin/sh\n[ -n "$X" ] && exec claude "$@"\nexec claude-capped "$@"\n',
    "AIA_INNER used elsewhere": '#!/bin/sh\nP="${AIA_INNER:-x}"\nexec claude-capped "$@"\n',
    "not a shell script": "#!/usr/bin/python3\nexec claude-capped\n",
    "no shebang": 'exec claude-capped "$@"\n',
    "windows line ends": '#!/bin/sh\r\nexec claude-capped "$@"\r\n',
    "binary": "#!/bin/sh\n\x00\xff exec claude-capped\n",
    "empty": "",
}


class Refusals(Base):
    def test_every_unrecognised_shape_is_refused_with_a_reason_and_the_file_untouched(self):
        for i, (why, text) in enumerate(REFUSED.items()):
            n = "claude-bot-r%d" % i
            p = os.path.join(self.bin, n)
            with open(p, "wb") as f:
                f.write(text.encode("utf-8", "surrogateescape") if "\xff" not in text else text.encode("latin-1"))
            os.chmod(p, 0o755)
            with self.subTest(why):
                before = open(p, "rb").read()
                rc, out, err = cli("fix", n, "--yes")
                self.assertEqual(rc, 1, why)
                self.assertTrue(err.strip(), why)
                self.assertIn("not changed", err, why)
                self.assertEqual(open(p, "rb").read(), before, why)
                self.assertEqual(self.backups(n), [], why)
                self.assertEqual(cli("fix", n)[0], 1, why)       # the dry run refuses just the same


class Undo(Base):
    def test_undo_restores_the_newest_backup_and_keeps_the_mode(self):
        p = self.wrapper("claude-bot-x", OLD, mode=0o750)
        cli("fix", "claude-bot-x", "--yes")
        rc, out, err = cli("undo", "claude-bot-x")
        self.assertEqual(rc, 0, err)
        self.assertEqual(open(p).read(), OLD)
        self.assertEqual(stat.S_IMODE(os.stat(p).st_mode), 0o750)
        self.assertEqual(self.backups("claude-bot-x"), [])

    def test_two_fixes_two_undos_newest_first(self):
        p = self.wrapper("claude-bot-x", OLD)
        cli("fix", "claude-bot-x", "--yes")
        with open(p, "w") as f:                               # the person changes the wrapper, then fixes it again
            f.write(OLD.replace("GIT_TOKEN", "GIT_TOKEN2"))
        cli("fix", "claude-bot-x", "--yes")
        self.assertEqual(len(self.backups("claude-bot-x")), 2)
        cli("undo", "claude-bot-x")
        self.assertIn("GIT_TOKEN2", open(p).read())
        self.assertNotIn("AIA_INNER", open(p).read())
        cli("undo", "claude-bot-x")
        self.assertEqual(open(p).read(), OLD)

    def test_without_a_backup_it_says_so(self):
        self.wrapper("claude-bot-x", OLD)
        rc, _, err = cli("undo", "claude-bot-x")
        self.assertEqual(rc, 1)
        self.assertIn("no backup", err)

    def test_undo_of_a_symlink_looks_beside_the_target(self):
        real_dir = os.path.join(self.tmp, "real")
        os.makedirs(real_dir)
        real = os.path.join(real_dir, "wrap.sh")
        open(real, "w").write(OLD)
        os.chmod(real, 0o755)
        os.symlink(real, os.path.join(self.bin, "claude-bot-x"))
        cli("fix", "claude-bot-x", "--yes")
        self.assertEqual(cli("undo", "claude-bot-x")[0], 0)
        self.assertEqual(open(real).read(), OLD)


class Cli(Base):
    def test_usage_errors_are_exit_two(self):
        for argv in ([], ["bogus"], ["fix"], ["check", "a", "b"], ["fix", "x", "--nope"], ["new", "x"]):
            self.assertEqual(cli(*argv)[0], 2, argv)

    def test_it_is_reachable_through_the_aia_cli(self):
        from aia import cli as aia_cli
        self.assertEqual(aia_cli.MODULES["identity"], "identity_tool")
