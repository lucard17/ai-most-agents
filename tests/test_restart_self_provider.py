"""`aia restart self --provider/--model`, `aia restart ask --provider/--model/--then` and `answer yes` restarting the asked
session by itself (docs/recipes-and-restart.md). Fakes: tmux and claude from helpers, a fake ai-most bridge."""

from __future__ import annotations

import io
import json
import os
import shlex
import types
from contextlib import redirect_stdout
from unittest import mock

import test_restart_provider as trp
from test_restart import BG, OLD, run

from aia import recipe, restart


class Base(trp.Provider):
    def setUp(self):
        super().setUp()
        trp.on_path(self, "claude-pa", "claude-pb")
        self.config({"providers": {"pa": "claude-pa", "pb": "claude-pb"},
                     "pa": {"base_url": "https://pa.invalid/anthropic", "model": "m-a", "family": "fam-a"},
                     "pb": {"base_url": "https://pb.invalid/anthropic", "model": "m-b", "family": "fam-b"}})
        self.pb = os.path.join(os.environ["AIA_PROVIDERS_DIR"], "pb", "claude")
        os.makedirs(self.pb, exist_ok=True)
        self.write(recipe.path("probe"), json.dumps({"name": "probe", "session_id": OLD, "cwd": self.wd,
                                                     "launcher": "claude-pa", "settings": {"model": "m-a"}}))
        with open(recipe.path("probe"), "rb") as f:
            self.before = f.read()
        os.environ["CLAUDE_CODE_SESSION_ID"] = OLD
        self.named(OLD, "probe")
        self.src = os.path.join(os.environ["AIA_PROJECTS"], "p", OLD + ".jsonl")       # the session's transcript
        self.assertTrue(os.path.isfile(self.src))
        self.proc(os.getpid(), 100, ["python3", "-m", "aia", "restart", "self"])  # called from the session's own shell
        self.req = os.path.join(self.tmp, "state", "restart", "self-%s.json" % OLD)

    def stop(self):
        from aia import hooks
        with redirect_stdout(io.StringIO()):
            hooks.stop({"session_id": OLD})


class SelfProvider(Base):
    def test_the_request_carries_the_options_and_the_fire_records_the_provider(self):
        with mock.patch("aia.sessions.check_wrapper", return_value=0):
            rc, out, err = run("self", "--provider", "pb", "--model", "m-x")
            self.assertEqual(rc, 0, err)
            self.assertIn("onto pb/m-x", out)
            with open(self.req) as f:
                self.assertEqual(json.load(f), {"sid": OLD, "name": "probe", "then": "/wake-up", "provider": "pb",
                                                "model": "m-x"})
            self.assertEqual(self.typed(), [])          # nothing during the turn
            self.stop()
        self.assertEqual(recipe.read("probe")["launcher"], "claude-pb")      # recorded, as `run --provider` does
        # the files follow at the start; here AIA_PROJECTS pins one projects root, so the transcript stays where it is
        self.assertTrue(os.path.isfile(self.src))
        self.assertEqual(self.lines()[0], "/exit")

    def test_a_refused_launch_rolls_the_provider_change_back(self):
        with mock.patch.object(restart, "run", return_value=1):
            self.assertEqual(run("self", "--provider", "pb")[0], 0)
            self.stop()
        self.assertTrue(os.path.isfile(self.src), "the transcript left the old provider's dir")
        rec = recipe.read("probe")
        self.assertNotEqual(rec.get("launcher"), "claude-pb")          # the recipe is as it was before the move

    def test_a_bad_provider_or_model_is_exit_2_and_no_request(self):
        for argv in (("--provider", "nonexistent"), ("--model", "bad model"), ("--provider",), ("--model", "")):
            rc, _, err = run("self", *argv)
            self.assertEqual(rc, 2, (argv, err))
            self.assertFalse(os.path.exists(self.req), argv)

    def test_a_non_claude_role_refuses_the_provider(self):
        fake = types.SimpleNamespace(name="mcode", article_name="an mcode")
        with mock.patch.object(restart.harness, "of", return_value=fake):
            rc, _, err = run("self", "--provider", "pb")
        self.assertEqual(rc, 2)
        self.assertIn("--provider is for Claude sessions", err)
        self.assertFalse(os.path.exists(self.req))

    def test_a_request_without_options_is_what_it_was(self):
        self.assertEqual(run("self")[0], 0)
        with open(self.req) as f:
            self.assertEqual(json.load(f), {"sid": OLD, "name": "probe", "then": "/wake-up"})
        with mock.patch.object(restart, "_run_with_provider", return_value=0) as r:
            self.stop()
        r.assert_called_once_with("probe", True, 120, "/wake-up", None, False)


class AskAnswer(Base):
    def setUp(self):
        super().setUp()
        self.log = os.path.join(self.tmp, "bridge.log")
        bridge = os.path.join(self.tmp, "aimost-fake")
        self.write(bridge, "#!/bin/sh\necho \"$@\" >> %s\n" % shlex.quote(self.log))
        os.chmod(bridge, 0o755)
        os.environ["AIA_AIMOST"] = bridge
        self.named(BG, "worker-1")

    def ask(self, as_session=BG, *argv):
        if as_session:
            os.environ["CLAUDE_CODE_SESSION_ID"] = as_session
        else:
            os.environ.pop("CLAUDE_CODE_SESSION_ID")
        try:
            return run("ask", "probe", *argv)
        finally:
            os.environ["CLAUDE_CODE_SESSION_ID"] = OLD

    def sent(self):
        return self.read(self.log) if os.path.exists(self.log) else ""

    def test_ask_stores_the_options_and_the_asker(self):
        rc, _, err = self.ask(BG, "--provider", "pb", "--model", "m-x", "--then", "/go")
        self.assertEqual(rc, 0, err)
        rec = restart._answers()["probe"]
        self.assertEqual((rec["by"], rec["provider"], rec["model"], rec["then"]), ("worker-1", "pb", "m-x", "/go"))
        self.assertIn("onto pb/m-x", self.sent())
        self.assertEqual(self.ask(None)[0], 0)
        self.assertEqual(restart._answers()["probe"]["by"], "-")      # a plain shell
        rc, _, err = self.ask(BG, "--provider", "nonexistent")
        self.assertEqual(rc, 2)

    def test_answer_yes_files_a_self_request_with_the_options(self):
        self.ask(BG, "--provider", "pb", "--model", "m-x", "--then", "/go")
        rc, out, err = self.answer(OLD, "yes", "go on")
        self.assertEqual(rc, 0, err)
        with open(self.req) as f:
            self.assertEqual(json.load(f), {"sid": OLD, "name": "probe", "then": "/go", "provider": "pb",
                                            "model": "m-x", "notify": "worker-1"})
        self.assertEqual(self.typed(), [])                          # nothing until the turn ends

    def test_answer_no_files_nothing(self):
        self.ask(BG, "--provider", "pb")
        self.assertEqual(self.answer(OLD, "no", "busy")[0], 0)
        self.assertFalse(os.path.exists(self.req))
        # a question of the old kind (no asker kept) is not turned into a restart either
        restart._store("probe", {"asked": 1})
        self.answer(OLD, "yes", "x")
        self.assertFalse(os.path.exists(self.req))

    def test_ls_shows_the_pending_request(self):
        self.ask(BG, "--provider", "pb", "--model", "m-x")
        self.answer(OLD, "yes", "go")
        _, out, _ = run("ls")
        self.assertIn("self: after this turn, → pb/m-x", [l for l in out.splitlines() if l.startswith("probe")][0])
        os.remove(self.req)
        self.assertNotIn("self:", run("ls")[1])

    def test_fire_after_answer_tells_the_asker_ok_and_failure(self):
        self.ask(BG, "--provider", "pb", "--model", "m-x")
        self.answer(OLD, "yes", "go")
        with mock.patch("aia.sessions.check_wrapper", return_value=0):
            self.stop()
        told = [l for l in self.sent().splitlines() if "restarted probe" in l]
        self.assertEqual(len(told), 1, self.sent())
        self.assertIn("inbox put worker-1 restarted probe on pb/m-x: ok --from aia-restart", told[0])
        # a refused launch: the failure line instead
        self.write(recipe.path("probe"), self.before.decode())
        self.named(OLD, "probe")
        self.ask(BG, "--provider", "pb")
        self.answer(OLD, "yes", "go")
        with mock.patch.object(restart, "run", return_value=1):
            self.stop()
        failed = [l for l in self.sent().splitlines() if "restarted probe on pb" in l and "FAILED" in l]
        self.assertEqual(len(failed), 1, self.sent())
        self.assertIn("(exit 1)", failed[0])

    def test_without_a_way_to_deliver_the_line_is_only_logged(self):
        self.ask(BG)
        self.answer(OLD, "yes", "go")
        os.environ["AIA_AIMOST"] = "-"
        with mock.patch.object(restart, "_run_with_provider", return_value=0):
            self.stop()                       # does not raise, nothing delivered
        self.assertEqual(self.sent().count("restarted probe"), 0)
