"""self-check spec — a wait is a decision, not a status: the Stop check, the PostToolUse nudge, the goal line."""

import io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout

from helpers import Isolated, SID

from aia import hooks, self_check
from test_ask_guard import prompt, say, tool

WAIT = "27 small ждут 08:00 — окно закрылось в 22:15, ждём следующего окна."


class Text(unittest.TestCase):
    def test_a_wait_on_a_window_or_a_clock_fires(self):
        for t in [WAIT,
                  "Жду до утра, потом продолжу.",
                  "Осталось ждать следующего окна сброса лимита.",
                  "Жду 8 часов, пока сервис поднимется.",
                  "I am waiting for the reset window at 08:00."]:
            self.assertIsNotNone(self_check.waits(t), t)

    def test_a_plain_answer_and_a_wait_without_a_window_do_not_fire(self):
        for t in ["Готово: коммит в main, тесты зелёные.",
                  "Жду ответа от сервера.",
                  "Прогноз: 22:50–22:55.",
                  "```\nждём до утра\n```",
                  "> жду окна в 08:00",
                  "«27 small ждут 08:00» — так она написала в треде.",
                  "platform-support написала: «жду вашего слова в моей сессии».",
                  "В логе: `waiting for window 08:00`.",
                  "В итоге остаются: ожидание окна/лимита — блок с целью.",
                  ""]:
            self.assertIsNone(self_check.waits(t), t)

    def test_conf_keeps_the_defaults_on_a_wrong_value(self):
        self.assertEqual(self_check.conf({"self_check": {"mode": "bogus", "every_tools": "x"}}), self_check.DEFAULTS)
        c = self_check.conf({"self_check": {"mode": "off", "every_tools": 0}})
        self.assertEqual((c["mode"], c["every_tools"]), ("off", 0))


class Guard(Isolated):
    def run_stop(self, text, **extra):
        path = os.path.join(self.tmp, "t.jsonl")
        records = [prompt("go"), say(text)] if isinstance(text, str) else text
        with open(path, "w") as f:
            for r in records:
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

    def test_block_mode_blocks_a_wait_once(self):
        got = self.run_stop(WAIT)  # the default mode is block
        self.assertEqual(got["decision"], "block")
        self.assertIn("wait is a decision", got["reason"])
        self.assertIsNone(self.run_stop(WAIT, stop_hook_active=True))  # the repeated stop passes — no loop

    def test_block_mode_passes_a_plain_answer(self):
        self.assertIsNone(self.run_stop("Готово: коммит в main, тесты зелёные."))

    def test_remind_marks_and_the_next_prompt_carries_the_line(self):
        self.config({"self_check": {"mode": "remind"}})
        self.assertIsNone(self.run_stop(WAIT))
        self.assertIn("wait", self.prompt_hook())
        self.assertEqual(self.prompt_hook(), "")  # once

    def test_off_does_nothing(self):
        self.config({"self_check": {"mode": "off"}})
        self.assertIsNone(self.run_stop(WAIT))
        self.assertEqual(self.prompt_hook(), "")

    def test_buttons_in_this_turn_pass(self):
        self.assertIsNone(self.run_stop([prompt("go")] + tool("AskUserQuestion", "answered A") + [say(WAIT)]))

    def test_no_person_is_never_judged(self):
        os.environ["CLAUDE_CODE_SESSION_KIND"] = "bg"
        try:
            self.assertIsNone(self.run_stop(WAIT))
        finally:
            os.environ.pop("CLAUDE_CODE_SESSION_KIND")

    def test_the_question_check_comes_first(self):
        got = self.run_stop(WAIT + "\n\nAgree?")
        self.assertIn("AskUserQuestion", got["reason"])

    def test_a_judged_answer_is_logged(self):
        self.run_stop(WAIT)
        self.run_stop("Готово.")
        with open(os.path.join(os.environ["AIA_STATE_DIR"], "self-check.log"), encoding="utf-8") as f:
            log = f.read()
        self.assertIn("stop mode=block wait=yes", log)
        self.assertIn("stop mode=block wait=no", log)


class CodexGuard(Isolated):
    """The same Stop check for a Codex payload (`turn_id`): the reason names the chat card."""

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

    def test_a_codex_wait_blocks_and_names_the_card(self):
        got = self.run_stop(WAIT)
        self.assertEqual(got["decision"], "block")
        self.assertIn("aimost post --ask", got["reason"])
        self.assertIsNone(self.run_stop(WAIT, stop_hook_active=True))


class Nudge(Isolated):
    """PostToolUse: the periodic self-check line, quoting the `Цель:` line of the pinned home's focus.md."""

    def setUp(self):
        super().setUp()
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(self.home)
        self.write(os.path.join(self.home, "focus.md"),
                   "Цель: перенести данные на новый сервер к утру.\nСледующий шаг: смотреть фидер.\n")
        pins = os.path.join(os.environ["AIA_DATA_DIR"], "pins")
        os.makedirs(pins)
        self.write(os.path.join(pins, SID), self.home + "\n")

    def tool_call(self):
        data = {"session_id": SID, "hook_event_name": "PostToolUse", "cwd": self.project,
                "tool_name": "Bash", "tool_input": {"command": "true"}}
        old, out = sys.stdin, io.StringIO()
        sys.stdin = io.StringIO(json.dumps(data))
        try:
            with redirect_stdout(out):
                hooks.main(["budget"])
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

    def test_the_nudge_fires_on_the_tool_threshold_and_quotes_the_goal(self):
        self.config({"self_check": {"every_tools": 2, "every_minutes": 0}})
        self.assertIsNone(self.tool_call())
        got = self.tool_call()
        ctx = got["hookSpecificOutput"]["additionalContext"]
        self.assertIn("перенести данные на новый сервер к утру", ctx)
        self.assertIn("приближает", ctx)
        self.assertIsNone(self.tool_call())  # not every call: the next one at 4

    def test_the_prompt_resets_the_turn_counter(self):
        self.config({"self_check": {"every_tools": 2, "every_minutes": 0}})
        self.assertIsNone(self.tool_call())
        self.prompt_hook()
        self.assertIsNone(self.tool_call())  # the count is 1 again
        self.assertIsNotNone(self.tool_call())

    def test_time_also_fires_the_nudge(self):
        self.config({"self_check": {"every_tools": 0, "every_minutes": 5}})
        os.environ["AIA_NOW"] = "1000"
        self.assertIsNone(self.tool_call())
        os.environ["AIA_NOW"] = "1400"  # 400 s is under the 600 s new-turn gap, 6.7 min is over 5
        got = self.tool_call()
        self.assertIn("Самопроверка", got["hookSpecificOutput"]["additionalContext"])

    def test_mode_off_silences_the_nudge(self):
        self.config({"self_check": {"mode": "off", "every_tools": 1}})
        self.assertIsNone(self.tool_call())


if __name__ == "__main__":
    unittest.main()
