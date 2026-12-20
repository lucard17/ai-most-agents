"""skills spec — a question to the person goes through AskUserQuestion (the Stop-hook guard)."""

import io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout

from helpers import Isolated, SID

from aia import ask_guard, compact, hooks


def prompt(text, kind="human"):
    return {"type": "user", "origin": {"kind": kind}, "message": {"role": "user", "content": text}}


def say(text):
    return {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": text}]}}


def tool(name, result="ok"):
    return [{"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t1", "name": name, "input": {}}]}},
            {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": result}]}}]


class Text(unittest.TestCase):
    def test_question_at_the_end(self):
        for t in ["I did X.\n\nAgree?", "Done.\n**Which one do we take?**", "Take option A? ",
                  "Summary.\nWhich one do we take?\n\n- A or B", "Ok.\nShould I go on? (it takes an hour)"]:
            self.assertTrue(ask_guard.ends_with_question(t), t)

    def test_not_a_question_to_the_person(self):
        for t in ["Why did it fail?\nThe cache was stale.\nFixed it.\nAll green.",
                  "Done.\n```\nif x?\n```",
                  "Done.\n## What is left?\n- nothing",
                  "See https://example.com/search?",
                  "Use `is it set?`",
                  "| col | ok? |",
                  "> was it fine?",
                  ""]:
            self.assertFalse(ask_guard.ends_with_question(t), t)


class Guard(Isolated):
    def run_stop(self, records, **extra):
        path = os.path.join(self.tmp, "t.jsonl")
        with open(path, "w") as f:
            for r in records:
                f.write(json.dumps(r) + "\n")
        data = dict({"session_id": SID, "transcript_path": path, "hook_event_name": "Stop", "cwd": self.project}, **extra)
        old, out = sys.stdin, io.StringIO()
        sys.stdin = io.StringIO(json.dumps(data))
        try:
            with redirect_stdout(out):
                rc = hooks.main(["stop"])
        finally:
            sys.stdin = old
        self.assertEqual(rc, 0)
        return json.loads(out.getvalue()) if out.getvalue().strip() else None

    def test_text_question_blocks(self):
        got = self.run_stop([prompt("rename it?"), say("I can rename it to X.\n\nAgree?")])
        self.assertEqual(got["decision"], "block")
        self.assertIn("AskUserQuestion", got["reason"])

    def test_buttons_in_this_turn_pass(self):
        recs = [prompt("go")] + tool("AskUserQuestion", "answered A") + [say("Doing A. Ok?")]
        self.assertIsNone(self.run_stop(recs))

    def test_buttons_in_an_earlier_turn_do_not_count(self):
        recs = [prompt("one")] + tool("AskUserQuestion") + [say("done."), prompt("two"), say("Shall I push?")]
        self.assertEqual(self.run_stop(recs)["decision"], "block")

    def test_no_question_passes(self):
        self.assertIsNone(self.run_stop([prompt("go")] + tool("Bash") + [say("Done, committed.")]))

    def test_repeated_stop_passes(self):
        self.assertIsNone(self.run_stop([prompt("x"), say("Agree?")], stop_hook_active=True))

    def test_background_session_passes(self):
        os.environ["CLAUDE_CODE_SESSION_KIND"] = "bg"
        try:
            self.assertIsNone(self.run_stop([prompt("x"), say("Agree?")]))
        finally:
            os.environ.pop("CLAUDE_CODE_SESSION_KIND")

    def test_print_session_passes(self):
        self.proc(os.getpid(), 900, ["python3"])
        self.proc(900, 1, ["/usr/bin/claude", "-p", "summarize"])
        self.assertIsNone(self.run_stop([prompt("x"), say("Agree?")]))

    def test_last_assistant_message_of_the_input_wins(self):
        got = self.run_stop([prompt("x"), say("Done.")], last_assistant_message="Done. Push it?")
        self.assertEqual(got["decision"], "block")

    def test_turn_starts_at_a_peer_message_too(self):
        recs = [prompt("one")] + tool("AskUserQuestion") + [say("ok"), prompt("msg", kind="peer"), say("Merge it?")]
        self.assertEqual(self.run_stop(recs)["decision"], "block")

    def test_system_note_does_not_start_a_turn(self):
        recs = [prompt("one")] + tool("AskUserQuestion") + [
            {"type": "user", "isMeta": True, "message": {"content": "<system-reminder>x</system-reminder>"}},
            say("Merge it?")]
        self.assertIsNone(self.run_stop(recs))

    def test_switched_off(self):
        self.config({"ask_guard": {"enabled": False}})
        self.assertIsNone(self.run_stop([prompt("x"), say("Agree?")]))

    def test_a_blocked_stop_does_not_fire_the_compaction(self):
        from aia import compact
        req = os.path.join(compact._dir(), SID + ".json")
        self.write(req, json.dumps({"sid": SID}))
        self.run_stop([prompt("x"), say("Agree?")])
        self.assertTrue(os.path.exists(req))  # still waiting for the real end of the turn

    def test_broken_transcript_is_silent(self):
        self.assertIsNone(self.run_stop([], transcript_path="/nonexistent"))


if __name__ == "__main__":
    unittest.main()


class CodexGuard(Isolated):
    """The Stop hook for a Codex payload (`turn_id`): the rollout is its transcript, `request_user_input` its buttons."""

    def rollout(self, records):
        path = os.path.join(self.tmp, "rollout.jsonl")
        with open(path, "w") as f:
            for r in records:
                f.write(json.dumps(r) + "\n")
        return path

    def run_stop(self, path, text, **extra):
        data = dict({"session_id": SID, "turn_id": "t1", "hook_event_name": "Stop", "cwd": self.project,
                     "transcript_path": path, "last_assistant_message": text}, **extra)
        old, out = sys.stdin, io.StringIO()
        sys.stdin = io.StringIO(json.dumps(data))
        try:
            with redirect_stdout(out):
                rc = hooks.main(["stop"])
        finally:
            sys.stdin = old
        self.assertEqual(rc, 0)
        return json.loads(out.getvalue()) if out.getvalue().strip() else None

    def task_started(self):
        return {"type": "event_msg", "payload": {"type": "task_started"}}

    def test_text_question_blocks_and_names_request_user_input(self):
        p = self.rollout([self.task_started()])
        got = self.run_stop(p, "I can rename it to X.\n\nAgree?")
        self.assertEqual(got["decision"], "block")
        self.assertIn("request_user_input", got["reason"])
        self.assertNotIn("AskUserQuestion", got["reason"])

    def test_request_user_input_in_this_turn_passes(self):
        p = self.rollout([
            self.task_started(),
            {"type": "response_item", "payload": {"type": "function_call", "name": "request_user_input"}},
            {"type": "response_item", "payload": {"type": "message", "role": "assistant",
                                                  "content": [{"type": "output_text", "text": "Doing A. Ok?"}]}},
        ])
        self.assertIsNone(self.run_stop(p, "Doing A. Ok?"))

    def test_request_user_input_item_completed_counts_too(self):
        p = self.rollout([
            self.task_started(),
            {"type": "event_msg", "payload": {"type": "item_completed",
                                              "item": {"type": "RequestUserInput"}}},
        ])
        self.assertIsNone(self.run_stop(p, "Agree?"))

    def test_a_call_in_an_earlier_turn_does_not_count(self):
        p = self.rollout([
            self.task_started(),
            {"type": "response_item", "payload": {"type": "function_call", "name": "request_user_input"}},
            self.task_started(),
        ])
        self.assertEqual(self.run_stop(p, "Shall I push?")["decision"], "block")

    def test_no_question_passes(self):
        p = self.rollout([self.task_started()])
        self.assertIsNone(self.run_stop(p, "Done, committed."))

    def test_repeated_stop_passes(self):
        p = self.rollout([self.task_started()])
        self.assertIsNone(self.run_stop(p, "Agree?", stop_hook_active=True))

    def test_codex_exec_has_no_person(self):
        self.proc(os.getpid(), 900, ["python3"])
        self.proc(900, 1, ["/usr/bin/codex", "exec", "resume", SID])
        p = self.rollout([self.task_started()])
        self.assertIsNone(self.run_stop(p, "Agree?"))

    def test_a_blocked_stop_does_not_fire_the_compaction(self):
        req = os.path.join(compact._dir(), SID + ".json")
        self.write(req, json.dumps({"sid": SID}))
        p = self.rollout([self.task_started()])
        self.run_stop(p, "Agree?")
        self.assertTrue(os.path.exists(req))
