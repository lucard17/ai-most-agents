"""An answer given in chat is typed into the open question dialog (docs/hooks-and-work-home.md, "An answer from chat").

The screens in fixtures/ask are captures of Claude Code 2.1.358: `run_*.json` — one dialog answered by the typist
(every screen it saw and the key it pressed), `*.txt` — single screens."""

import io
import json
import os
import subprocess
import unittest
from contextlib import redirect_stdout
from unittest import mock

from helpers import Isolated, SID

from aia import ask_answer, config, dispatch, hooks, idle, limits, locks, sleep, state

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "ask")
RUNS = ("one", "one_text", "two", "multi", "multi_text", "mix", "long", "md")


def run_of(name):
    with open(os.path.join(FIXTURES, "run_%s.json" % name), encoding="utf-8") as f:
        return json.load(f)


def screen(name):
    with open(os.path.join(FIXTURES, name + ".txt"), encoding="utf-8") as f:
        return f.read()


class Replay:
    """A pane that shows the recorded screens: a key moves on only when it is the recorded one."""

    def __init__(self, run):
        self.steps, self.final, self.at, self.sent = run["steps"], run["final"], 0, []

    def screen(self):
        return self.steps[self.at]["screen"] if self.at < len(self.steps) else self.final

    def _press(self, kind, value):
        self.sent.append(value if kind == "key" else "text:" + value)
        if self.at < len(self.steps) and (kind in self.steps[self.at]) and (
                kind == "text" or self.steps[self.at]["key"] == value):
            self.at += 1
        return True

    def key(self, name):
        return self._press("key", name)

    def text(self, text):
        return self._press("text", text)


class Still:
    """A pane whose screen never changes."""

    def __init__(self, text):
        self.shown, self.sent = text, []

    def screen(self):
        return self.shown

    def key(self, name):
        self.sent.append(name)
        return True

    def text(self, text):
        self.sent.append("text:" + text)
        return True


def typist(term, run, answer=None):
    return ask_answer.Typist(term, run["spec"]["parts"], answer or run["answer"], wait=0.05, pause=0)


class Keys(unittest.TestCase):
    def check(self, name, keys):
        run = run_of(name)
        term = Replay(run)
        self.assertEqual(typist(term, run).run(), "typed")
        self.assertEqual(term.sent, keys)

    def test_single_choice(self):
        self.check("one", ["2"])
        self.check("long", ["2"])      # a long wrapped Russian question
        self.check("md", ["2"])        # markdown and a line break in the question

    def test_free_text_goes_to_the_type_something_row_on_one_line(self):
        self.check("one_text", ["Down", "Down", "Down", "text:a colour of my own second line", "Enter"])

    def test_multi_select_and_its_free_text(self):
        self.check("multi", ["1", "3", "Down", "Down", "Down", "Down", "Enter"])
        self.check("multi_text", ["Down", "Down", "Down", "text:only the docs, please", "Down", "Enter"])

    def test_several_questions_and_the_submit_screen(self):
        self.check("two", ["3", "2", "1"])
        self.check("mix", ["2", "3", "Down", "Down", "Down", "Down", "Enter", "Down", "Down", "Down",
                           "text:own text", "Enter", "1"])


class NothingPressed(unittest.TestCase):
    def nothing(self, shown, run_name="one", answer=None):
        run = run_of(run_name)
        term = Still(shown)
        self.assertEqual(typist(term, run, answer).run(), "no-dialog")
        self.assertEqual(term.sent, [])

    def test_another_question_on_the_screen(self):
        self.nothing(run_of("md")["steps"][0]["screen"])
        self.nothing(run_of("multi")["steps"][0]["screen"])
        self.nothing(run_of("two")["steps"][0]["screen"])  # the same first question inside a set of two

    def test_the_same_question_with_other_options(self):
        shown = run_of("one")["steps"][0]["screen"]
        self.nothing(shown.replace("Green", "Green tea"))
        self.nothing(shown.replace("calm", "loud"))
        self.nothing(shown.replace("should the button be", "should the banner be"))

    def test_an_input_line_and_a_closed_dialog(self):
        self.nothing(screen("input_line"))
        self.nothing(screen("closed"))
        self.nothing("")
        self.nothing(None)
        # the dialog's text quoted above the input line is not an open dialog
        self.nothing(run_of("one")["steps"][0]["screen"] + screen("input_line"))

    def test_a_question_cut_off_by_a_small_pane(self):
        self.nothing(screen("long_clipped"), "long")

    def test_a_narrow_pane_still_shows_the_question(self):
        run = run_of("long")
        self.assertEqual(ask_answer.Typist(Still(""), run["spec"]["parts"], run["answer"]).which(
            ask_answer.parse(screen("long_narrow"))), 0)

    def test_text_somebody_else_typed_is_left_alone(self):
        term = Still(screen("one_other_typed"))
        self.assertIn("another text", typist(term, run_of("one")).run())
        self.assertEqual(term.sent, [])

    def test_the_submit_screen_is_not_sent_with_other_answers(self):
        run = run_of("two")
        term = Still(screen("two_review"))
        t = typist(term, run, {"1": "Red", "2": "Small"})
        t.done = {0, 1}
        self.assertIn("other answers", t.run())
        self.assertEqual(term.sent, [])

    def test_a_key_that_changes_nothing_stops(self):
        run = run_of("one")
        term = Still(run["steps"][0]["screen"])
        self.assertIn("did not change", typist(term, run).run())
        self.assertEqual(term.sent, ["2"])

    def test_copy_mode_shows_no_dialog(self):
        adapter = mock.Mock()
        adapter.run.return_value = "1\n"
        self.assertIsNone(ask_answer.PaneTerm(adapter, "%1").screen())
        adapter.screen.assert_not_called()


class Answers(unittest.TestCase):
    def test_labels_and_free_text(self):
        part = ask_answer.Part(run_of("multi")["spec"]["parts"][0])
        self.assertEqual(ask_answer.Want(part, "End to end, Unit tests").picks, [0, 2])
        self.assertEqual(ask_answer.Want(part, "Unit tests and more").text, "Unit tests and more")
        self.assertEqual(ask_answer.Want(part, "a\x1b\nb").text, "a b")  # no control key hides in a text

    def test_a_shortened_button_is_its_full_label(self):
        full = "Wait until the morning and roll everything out under the eye of the on-call engineer"
        part = ask_answer.Part({"title": "Deploy", "text": "How?", "options": [full[:39] + "…"],
                                "explain": [full + " — the safest"]})
        self.assertEqual(part.index(full), 0)
        self.assertEqual(part.index(full[:39] + "…"), 0)
        self.assertIn(ask_answer.nows(full + "the safest"), part.blocks[0])


AIMOST = """#!/bin/sh
cat %s
"""


class Watch(Isolated):
    TOOL = "toolu_1"

    def setUp(self):
        super().setUp()
        self.run_ = run_of("one")
        self.answer_file = os.path.join(self.tmp, "record.json")
        fake = os.path.join(self.tmp, "aimost")
        with open(fake, "w") as f:
            f.write(AIMOST % self.answer_file)
        os.chmod(fake, 0o755)
        os.environ["AIA_AIMOST"] = fake
        self.record()
        self.pid = 4242
        self.proc(self.pid, ["claude"])
        self.transcript = os.path.join(self.tmp, "t.jsonl")
        open(self.transcript, "w").close()

    def proc(self, pid, args):
        d = os.path.join(os.environ["AIA_PROC"], str(pid))
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "stat"), "w") as f:
            f.write("%d (claude) S %s" % (pid, " ".join(["1"] * 30)))

    def record(self, **over):
        rec = dict({"q": "ask-1", "tool": self.TOOL, "state": "answered", "where": "chat", "answer": {"1": "Green"},
                    "spec": self.run_["spec"]}, **over)
        with open(self.answer_file, "w") as f:
            json.dump(dict(rec, questions=[rec]), f)

    def result(self):
        with open(self.transcript, "a") as f:
            f.write(json.dumps({"message": {"content": [{"type": "tool_result", "tool_use_id": self.TOOL}]}}) + "\n")

    def watch(self, term, sleep=None, **conf):
        cfg = {"ask_answer": dict({"poll": 0, "tries": 3}, **conf)}
        calls = []

        def nap(s):
            calls.append(s)
            self.assertLess(len(calls), 50, "the watcher does not end")
            if sleep:
                sleep(len(calls))
        return ask_answer.watch(cfg, self.TOOL, self.pid, "", self.transcript, "alice", "alice", term=term, sleep=nap)

    def test_an_answer_is_typed_and_the_log_holds_no_text(self):
        term = Replay(self.run_)
        press = term.key

        def key(name):
            self.result()
            return press(name)
        term.key = key
        self.assertEqual(self.watch(term), "answered from outside")
        self.assertEqual(term.sent, ["2"])
        log = state.read_log("ask-answer")
        self.assertIn("q=ask-1 tool=toolu_1 typed", log)
        for text in ("Green", "color", "button"):
            self.assertNotIn(text, log)

    def test_ends_without_a_key(self):
        term = Replay(self.run_)
        self.record(where="terminal")
        self.assertEqual(self.watch(term), "answered in the terminal")
        self.record(state="cancelled", where=None)
        self.assertEqual(self.watch(term), "cancelled")
        self.record(state="open", where=None, answer=None)
        self.assertEqual(self.watch(term, max_hours=0), "expired")
        self.assertEqual(self.watch(term, sleep=lambda n: self.result()), "dialog closed")
        open(self.transcript, "w").close()
        os.unlink(os.path.join(os.environ["AIA_PROC"], str(self.pid), "stat"))
        self.assertEqual(self.watch(term), "session gone")
        self.assertEqual(term.sent, [])

    def test_part_of_an_answer_waits_and_a_failing_aimost_is_retried(self):
        self.record(spec=run_of("two")["spec"])  # one of two parts answered
        term = Replay(self.run_)

        def later(n):
            if n == 2:
                os.unlink(self.answer_file)  # aimost fails now
            if n == 4:
                self.result()
        self.assertEqual(self.watch(term, sleep=later), "dialog closed")
        self.assertEqual(term.sent, [])

    def test_gives_up_after_the_tries(self):
        term = Still(screen("input_line"))
        self.assertEqual(self.watch(term), "gave up")
        self.assertEqual(term.sent, [])
        self.assertEqual(state.read_log("ask-answer").count("no-dialog"), 3)

    def test_a_locked_session_is_not_typed_into(self):
        term = Replay(self.run_)
        holder = subprocess.Popen(["flock", locks.lock_path("session-alice"), "-c", "echo held; sleep 30"],
                                  stdout=subprocess.PIPE)
        try:
            holder.stdout.readline()
            with mock.patch.object(ask_answer, "LOCK_WAIT", 0):
                self.assertEqual(self.watch(term, tries=1), "gave up")
        finally:
            holder.kill()
            holder.wait()
            holder.stdout.close()
        self.assertEqual(term.sent, [])


class Closing(Still):
    """A pane whose dialog closes at the first key."""

    def key(self, name):
        self.shown = screen("closed")
        return super().key(name)


class Once(Isolated):
    """A session without the hook: the pass finds its open dialog (a single question wrapped over five `│` lines)."""

    TOOL = "toolu_9"

    def setUp(self):
        super().setUp()
        self.spec = run_of("long")["spec"]
        self.record_file = os.path.join(self.tmp, "record.json")
        fake = os.path.join(self.tmp, "aimost")
        with open(fake, "w") as f:
            f.write(AIMOST % self.record_file)
        os.chmod(fake, 0o755)
        os.environ["AIA_AIMOST"] = fake
        os.environ["AIA_NOW"] = "1000000"
        self.record()
        self.world["agents"] = [{"sessionId": SID, "pid": 4242, "kind": "interactive", "name": "alice"}]
        self.save_world()
        self.transcript = os.path.join(self.tmp, "projects", "p", SID + ".jsonl")
        self.line({"type": "tool_use", "id": self.TOOL, "name": "AskUserQuestion"})
        self.term = Closing(screen("long_narrow"))
        patcher = mock.patch.object(ask_answer, "pane_term", lambda cfg, pid: self.term)
        patcher.start()
        self.addCleanup(patcher.stop)

    def record(self, **over):
        rec = dict({"q": "ask-9", "tool": self.TOOL, "session": SID, "asked": "terminal", "state": "answered",
                    "where": "chat", "at": 999000 * 1000, "answer": {"1": "Катить по одному хосту прямо сейчас"},
                    "spec": self.spec}, **over)
        with open(self.record_file, "w") as f:
            json.dump({"questions": [rec]}, f)

    def line(self, block):
        with open(self.transcript, "a") as f:
            f.write(json.dumps({"message": {"content": [block]}}) + "\n")

    def once(self, **kw):
        return ask_answer.once(config.load(), **kw)

    def test_the_open_dialog_of_a_live_session_is_answered(self):
        self.assertEqual(self.once(), [("ask-9", "typed")])
        self.assertEqual(self.term.sent, ["2"])
        self.assertIn("q=ask-9 tool=toolu_9 once: typed", state.read_log("ask-answer"))

    def test_the_bridge_is_not_asked_while_no_session_can_have_a_dialog(self):
        for status in ("idle", "busy"):
            self.world["agents"][0]["status"] = status
            self.save_world()
            with mock.patch.object(ask_answer, "_aimost_json", side_effect=AssertionError("asked")):
                self.assertEqual(self.once(), [])
        self.world["agents"][0]["status"] = "waiting"
        self.save_world()
        self.assertEqual(self.once(), [("ask-9", "typed")])

    def test_dry_run_presses_nothing(self):
        out = io.StringIO()
        with redirect_stdout(out):
            ask_answer.main(["once", "--dry-run"])
        self.assertEqual(out.getvalue(), "ask-9 would type\n")
        self.assertEqual(self.term.sent, [])

    def test_no_key_for_a_closed_old_or_watched_question(self):
        holder = subprocess.Popen(["flock", locks.lock_path("ask-" + self.TOOL), "-c", "echo held; sleep 30"],
                                  stdout=subprocess.PIPE)
        try:
            holder.stdout.readline()
            self.assertEqual(self.once(), [("ask-9", "watched")])
        finally:
            holder.kill()
            holder.wait()
            holder.stdout.close()
        for over in ({"where": "terminal"}, {"asked": "local"}, {"at": (1000000 - 90000) * 1000}, {"state": "open"}):
            self.record(**over)
            self.assertEqual(self.once(), [], over)
        self.record(session="another")
        self.assertEqual(self.once(), [("ask-9", "no live session")])
        self.record(tool="toolu_other")
        self.assertEqual(self.once(), [("ask-9", "no transcript of the dialog")])
        self.record()
        self.line({"type": "tool_result", "tool_use_id": self.TOOL})
        self.assertEqual(self.once(), [("ask-9", "dialog closed")])
        self.term.shown = screen("input_line")
        self.assertEqual(self.once(), [("ask-9", "no-dialog")])
        self.assertEqual(self.term.sent, [])

    def test_the_dispatcher_runs_the_pass_only_when_switched_on(self):
        with mock.patch.object(limits, "collect", return_value=[]), mock.patch.object(idle, "_pass", return_value=0), \
                mock.patch.object(sleep, "_pass", return_value=0):
            res = dispatch.once(config.load(), capture=True)
            self.assertEqual(res["steps"]["ask"], {"count": 0, "skipped": "off"})
            self.assertEqual(self.term.sent, [])
            self.config({"ask_answer": {"dispatch": True}}, user=True)
            res = dispatch.once(config.load(), capture=True)
        self.assertEqual(res["steps"]["ask"]["count"], 1)
        self.assertEqual(self.term.sent, ["2"])
        self.assertIn("ask 1", state.read_log("dispatch"))


class Hook(Isolated):
    def fire(self, **over):
        data = dict({"tool_name": "AskUserQuestion", "tool_use_id": "toolu_1", "session_id": SID,
                     "transcript_path": "/t.jsonl", "cwd": self.project}, **over)
        out = io.StringIO()
        with mock.patch.object(ask_answer.subprocess, "Popen") as popen, \
                mock.patch.object(ask_answer.procs, "claude_ancestor", return_value=77), redirect_stdout(out):
            ask_answer.hook(data)
        self.assertEqual(out.getvalue(), "")  # never refuses or changes the question
        return popen

    def setUp(self):
        super().setUp()
        os.environ["AIA_AIMOST"] = "/bin/true"
        os.environ["TMUX_PANE"] = "%1"

    def test_starts_one_detached_watcher(self):
        popen = self.fire()
        popen.assert_called_once()
        args = popen.call_args[0][0]
        self.assertEqual(args[1:5], ["-m", "aia", "ask", "watch"])
        self.assertEqual(args[args.index("--tool") + 1], "toolu_1")
        self.assertEqual(args[args.index("--pid") + 1], "77")
        self.assertTrue(popen.call_args[1]["start_new_session"])
        self.assertIs(hooks.ask_answer, ask_answer)

    def test_no_watcher(self):
        self.fire(agent_id="a1").assert_not_called()
        self.fire(turn_id="t1").assert_not_called()
        self.fire(tool_name="Bash").assert_not_called()
        os.environ["CLAUDE_CODE_SESSION_KIND"] = "bg"
        self.fire().assert_not_called()
        del os.environ["CLAUDE_CODE_SESSION_KIND"]
        with mock.patch.object(ask_answer.procs, "cmdline", return_value=["claude", "-p", "x"]):
            self.fire().assert_not_called()
        del os.environ["TMUX_PANE"]
        self.fire().assert_not_called()
        os.environ["TMUX_PANE"] = "%1"
        os.environ["AIA_AIMOST"] = "-"
        self.fire().assert_not_called()
        os.environ["AIA_AIMOST"] = "/bin/true"
        self.config({"ask_answer": {"enabled": False}}, user=True)
        self.fire().assert_not_called()

    def test_one_watcher_per_tool_use(self):
        holder = subprocess.Popen(["flock", locks.lock_path("ask-toolu_1"), "-c", "echo held; sleep 30"],
                                  stdout=subprocess.PIPE)
        try:
            holder.stdout.readline()
            with mock.patch.object(ask_answer, "watch") as watch:
                self.assertEqual(ask_answer.main(["watch", "--tool", "toolu_1", "--pid", "1"]), 0)
            watch.assert_not_called()
        finally:
            holder.kill()
            holder.wait()
            holder.stdout.close()


if __name__ == "__main__":
    unittest.main()
