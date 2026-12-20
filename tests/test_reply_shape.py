"""reply-shape spec — the Stop hook judges the shape of the last answer: a wall of text, three modes, a log."""

import io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout

from helpers import Isolated, SID

from aia import hooks, reply_shape, session_config
from test_ask_guard import prompt, say

WALL = ("The change touches the loader and the cache and the retry policy and the way the results are written back to "
        "the store, and it keeps the old behaviour for the callers that never set the flag, which is most of them. ") * 4
LISTED = "The point first.\n\n" + "\n".join("- item %d of the change that is long enough to count" % i for i in range(12))


class Rules(unittest.TestCase):
    S = {"short": 600, "paragraph_chars": 900, "paragraph_lines": 6, "code_share": 0.5}

    def rule(self, text):
        return reply_shape.rule(text, self.S)

    def test_a_plain_wall_fires_and_the_same_text_with_a_list_passes(self):
        self.assertGreater(len(WALL), 800)
        self.assertEqual(self.rule(WALL), "no-markup")
        self.assertIsNone(self.rule("\n\n".join(["**Point.** " + WALL[:250]] * 4)))  # short paragraphs with bold
        self.assertIsNone(self.rule(LISTED))

    def test_short_answers_pass(self):
        self.assertIsNone(self.rule("Done, committed."))
        self.assertIsNone(self.rule("x" * 600))

    def test_one_long_paragraph_in_a_marked_up_answer_fires(self):
        text = "## Result\n\n- ok\n\n" + "word " * 200
        self.assertEqual(self.rule(text), "long-paragraph")

    def test_six_lines_without_a_blank_line_fire(self):
        text = "- ok\n\n" + "\n".join("a line of plain prose number %d that goes on a bit" % i for i in range(8)) + "\n\n" + "y" * 600
        self.assertEqual(self.rule(text), "long-paragraph")

    def test_a_list_is_not_a_long_paragraph(self):
        self.assertIsNone(self.rule(LISTED))

    def test_code_and_quotes_are_cut_and_mostly_code_passes(self):
        self.assertIsNone(self.rule("Output:\n```\n" + "line of output\n" * 200 + "```\n"))
        self.assertIsNone(self.rule("> " + "quoted " * 200))
        self.assertIsNone(self.rule(WALL[:700] + "\n```\n" + "line of output\n" * 200 + "```\n"))  # prose + mostly code
        self.assertEqual(self.rule(WALL + "\n```\nx\n```\n"), "no-markup")

    def test_characters_not_bytes(self):
        self.assertIsNone(self.rule("я" * 400))  # 800 bytes, 400 characters


class Guard(Isolated):
    def run_stop(self, text, **extra):
        path = os.path.join(self.tmp, "t.jsonl")
        with open(path, "w") as f:
            for r in [prompt("go"), say(text)]:
                f.write(json.dumps(r) + "\n")
        data = dict({"session_id": SID, "transcript_path": path, "cwd": self.project}, **extra)
        old, out = sys.stdin, io.StringIO()
        sys.stdin = io.StringIO(json.dumps(data))
        try:
            with redirect_stdout(out):
                hooks.main(["stop"])
        finally:
            sys.stdin = old
        return json.loads(out.getvalue()) if out.getvalue().strip() else None

    def prompt_hook(self, text="next"):
        old, out = sys.stdin, io.StringIO()
        sys.stdin = io.StringIO(json.dumps({"session_id": SID, "prompt": text, "cwd": self.project}))
        try:
            with redirect_stdout(out):
                hooks.main(["prompt"])
        finally:
            sys.stdin = old
        return out.getvalue()

    def test_block_mode_blocks_a_wall_once(self):
        self.config({"reply_shape": {"mode": "block"}})
        got = self.run_stop(WALL)
        self.assertEqual(got["decision"], "block")
        self.assertIn("structure", got["reason"])
        self.assertIsNone(self.run_stop(WALL, stop_hook_active=True))  # the repeated stop passes — no loop

    def test_block_mode_passes_a_list_and_a_short_answer(self):
        self.config({"reply_shape": {"mode": "block"}})
        self.assertIsNone(self.run_stop(LISTED))
        self.assertIsNone(self.run_stop("Done."))

    def test_remind_does_not_block_and_the_next_prompt_carries_one_line(self):
        self.assertIsNone(self.run_stop(WALL))  # the default is remind
        out = self.prompt_hook()
        self.assertIn("wall of text", out)
        self.assertEqual(self.prompt_hook(), "")  # once

    def test_off_does_nothing(self):
        self.config({"reply_shape": {"mode": "off"}})
        self.assertIsNone(self.run_stop(WALL))
        self.assertEqual(self.prompt_hook(), "")

    def test_a_session_without_a_person_is_never_judged(self):
        self.config({"reply_shape": {"mode": "block"}})
        os.environ["CLAUDE_CODE_SESSION_KIND"] = "bg"
        try:
            self.assertIsNone(self.run_stop(WALL))
        finally:
            os.environ.pop("CLAUDE_CODE_SESSION_KIND")

    def test_the_question_check_comes_first(self):
        self.config({"reply_shape": {"mode": "block"}})
        self.assertIn("AskUserQuestion", self.run_stop(WALL + "\n\nAgree?")["reason"])

    def test_every_answer_is_logged_and_stats_counts_the_firings(self):
        self.config({"reply_shape": {"mode": "remind"}})
        self.run_stop(WALL)
        self.run_stop("Done.")
        rows = reply_shape.log_rows()
        self.assertEqual([bool(r["rule"]) for r in rows], [True, False])
        self.assertEqual(rows[0]["len"], len(WALL))
        self.assertIn("1 of 2", reply_shape.stats_line(0))

    def test_session_config_sets_the_mode_per_session(self):
        out = session_config.handle({"session_id": SID, "prompt": "/session-config reply-shape block",
                                     "cwd": self.project})
        self.assertIn("block", out)
        self.assertEqual(self.run_stop(WALL)["decision"], "block")
        session_config.handle({"session_id": SID, "prompt": "/session-config reply-shape default", "cwd": self.project})
        self.assertIsNone(self.run_stop(WALL))
        self.assertIn("reply-shape", session_config.handle({"session_id": SID, "prompt": "/session-config bogus",
                                                            "cwd": self.project}))


if __name__ == "__main__":
    unittest.main()


class CodexGuard(Isolated):
    """The same checks for a Codex Stop / UserPromptSubmit payload (`turn_id`): the rollout and last_assistant_message."""

    def setUp(self):
        super().setUp()
        self.sid = "01a29240-fbb2-7dc1-b45a-c47407c84c82"
        self.write(os.environ["AIA_CODEX_WAKE_LIST"],
                   'version = 1\n\n[[entry]]\nname = "cx-role"\nadapter = "codex"\nargs = ["-C", "%s"]\n' % self.project)
        self.write(os.environ["AIA_CODEX_SESSIONS"], json.dumps({"cx-role": self.sid}))

    def run_stop(self, text, **extra):
        path = os.path.join(self.tmp, "rollout.jsonl")
        with open(path, "w") as f:
            for r in [{"type": "event_msg", "payload": {"type": "task_started"}},
                      {"type": "response_item", "payload": {"type": "message", "role": "assistant",
                                                            "content": [{"type": "output_text", "text": text}]}}]:
                f.write(json.dumps(r) + "\n")
        data = dict({"session_id": self.sid, "turn_id": "t1", "hook_event_name": "Stop", "cwd": self.project,
                     "transcript_path": path, "last_assistant_message": text}, **extra)
        old, out = sys.stdin, io.StringIO()
        sys.stdin = io.StringIO(json.dumps(data))
        try:
            with redirect_stdout(out):
                hooks.main(["stop"])
        finally:
            sys.stdin = old
        return json.loads(out.getvalue()) if out.getvalue().strip() else None

    def prompt_hook(self, text="next"):
        data = {"session_id": self.sid, "turn_id": "t2", "hook_event_name": "UserPromptSubmit", "cwd": self.project,
                "prompt": text}
        old, out = sys.stdin, io.StringIO()
        sys.stdin = io.StringIO(json.dumps(data))
        try:
            with redirect_stdout(out):
                hooks.main(["prompt"])
        finally:
            sys.stdin = old
        return out.getvalue()

    def test_block_mode_blocks_a_codex_wall_once(self):
        self.config({"reply_shape": {"mode": "block"}})
        got = self.run_stop(WALL)
        self.assertEqual(got["decision"], "block")
        self.assertIn("structure", got["reason"])
        self.assertIsNone(self.run_stop(WALL, stop_hook_active=True))

    def test_remind_mode_and_the_next_codex_prompt_carries_the_line(self):
        self.assertIsNone(self.run_stop(WALL))
        out = self.prompt_hook()
        self.assertIn("wall of text", out)
        self.assertIn("UserPromptSubmit", out)
        self.assertEqual(self.prompt_hook(), "")

    def test_a_codex_exec_session_is_not_judged(self):
        self.config({"reply_shape": {"mode": "block"}})
        self.proc(os.getpid(), 900, ["python3"])
        self.proc(900, 1, ["/usr/bin/codex", "exec", "resume", self.sid])
        self.assertIsNone(self.run_stop(WALL))

    def test_question_check_comes_first_for_codex(self):
        self.config({"reply_shape": {"mode": "block"}})
        got = self.run_stop(WALL + "\n\nAgree?")
        self.assertIn("request_user_input", got["reason"])

    def test_codex_session_config_sets_the_reply_shape_mode(self):
        out = session_config.handle({"session_id": self.sid, "prompt": "/session-config reply-shape block",
                                     "cwd": self.project})
        self.assertIn("reply shape: block", out)
        self.assertEqual(self.run_stop(WALL)["decision"], "block")
        session_config.handle({"session_id": self.sid, "prompt": "/session-config reply-shape default",
                               "cwd": self.project})
        self.assertIsNone(self.run_stop(WALL))
