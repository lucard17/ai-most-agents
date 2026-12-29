# Self-check — a wait is a decision, not a status

An agent that works long can take a formal rule — a feeder's start window, a «wait for reinit», a watcher on the wrong
object — for a fact and report the wait as a normal status while the owner waits for the result. The self-check makes
the question «is what I am doing now what the owner needs — which goal does it serve?» come back by itself: the goal is
written down in the home, the PostToolUse hook nudges a long turn, the Stop hook sends back a turn that ends reporting a
wait. `src/aia/self_check.py`.

## The goal line in `focus.md`

`focus.md`, the work home's brief for the first moves (`docs/hooks-and-work-home.md`), carries the owner's goal for
now as a line `Цель: <what the owner waits for now>` (also `Goal:`). `/pre-compact` and `/self-compact` write it
first; the PostToolUse nudge quotes it — the question «what is the goal?» has a written answer.
Test: `tests/test_self_check.py::Nudge::test_the_nudge_fires_on_the_tool_threshold_and_quotes_the_goal`.

## What counts as a wait

A sentence with a waiting word (`жду`, `ждём`, `ждёт`, `ждут`, `ожидаю`, `подожду`, `простой`,
`waiting for` …) and a window, a clock time, a day or a count of hours (`окно`, `сброс`, `лимит`, `таймер`,
`расписание`, `08:00`, `до утра`, `через 2 часа` …); fenced code, block quotes, quotations (`«…»`, `“…”`, `"…"`) and
inline code are cut — a quotation of someone else's words is not a report. A wait without a window or time
(«жду ответа от сервера») is not judged. Waiting for the owner's answer, word or decision without an open question
card is judged not here but by the ai-most bridge's `wait-guard` Stop hook
([ai-most!328](https://github.com/lucard17/ai-most/pull/328/changes), once the bridge release with it is installed):
no question card — no answer.
Test: `tests/test_self_check.py::Text::test_a_wait_on_a_window_or_a_clock_fires`,
`tests/test_self_check.py::Text::test_a_plain_answer_and_a_wait_without_a_window_do_not_fire`.

## The Stop check

The Stop hook (`docs/hooks-and-work-home.md`, `Stop`) runs it after `ask_guard` and `reply_shape`. Modes
(`self_check.mode`, default `block`):

- `off` — nothing;
- `remind` — no block: a mark, and the next prompt carries one line (`hooks.prompt`);
- `block` — the stop is blocked once per turn (`stop_hook_active` passes): the reason asks to name the goal (the
  `Цель:` line), the rule and the contradiction with the goal; to propose a bypass or ask the owner with a card
  (`AskUserQuestion`; for Codex a chat card `aimost post --ask`); to watch the result event (job finished), not an
  intermediate object; to check the premise of an action already done (measure the effect, revert if it did not
  hold), and — when the wait is justified — to say in one line until which event and why.

A question asked with buttons in the same turn passes; a session without a person (background, `-p`) is never judged;
every judged answer is one line in `{state}/self-check.log`. Test:
`tests/test_self_check.py::Guard::test_block_mode_blocks_a_wait_once`,
`tests/test_self_check.py::Guard::test_block_mode_passes_a_plain_answer`,
`tests/test_self_check.py::Guard::test_remind_marks_and_the_next_prompt_carries_the_line`,
`tests/test_self_check.py::Guard::test_off_does_nothing`,
`tests/test_self_check.py::Guard::test_buttons_in_this_turn_pass`,
`tests/test_self_check.py::Guard::test_no_person_is_never_judged`,
`tests/test_self_check.py::Guard::test_the_question_check_comes_first`,
`tests/test_self_check.py::Guard::test_a_judged_answer_is_logged`,
`tests/test_self_check.py::CodexGuard::test_a_codex_wait_blocks_and_names_the_card`.

## The PostToolUse nudge

The PostToolUse hook entry (`aia hook budget`) also runs the self-check. One turn's tool calls are counted per session
id: after `self_check.every_tools` (12) calls of one turn, and at most once in `self_check.every_minutes` (10) minutes,
the hook adds one line to the context — `Самопроверка: то ли я делаю?` with the `Цель:` line of the home, then: does
what I do now bring it closer? what am I waiting for and is it what the owner needs now? a rule/window/limit against
the goal — say so and ask; after an action check the premise; a watcher — on the result event. A prompt
(`UserPromptSubmit`) or a gap longer than 10 minutes starts the count over. `self_check.mode = off` silences the
nudge; `every_tools = 0` and `every_minutes = 0` turn it off by itself. Test:
`tests/test_self_check.py::Nudge::test_the_nudge_fires_on_the_tool_threshold_and_quotes_the_goal`,
`tests/test_self_check.py::Nudge::test_the_prompt_resets_the_turn_counter`,
`tests/test_self_check.py::Nudge::test_time_also_fires_the_nudge`,
`tests/test_self_check.py::Nudge::test_mode_off_silences_the_nudge`,
`tests/test_self_check.py::Text::test_conf_keeps_the_defaults_on_a_wrong_value`.

## Config

`self_check.mode` (`block` | `remind` | `off`), `self_check.every_tools` (12), `self_check.every_minutes` (10) in
`~/.config/ai-most-agents/config.json` (`src/aia/config.py`). The per-session override and `aia stats` count are not
there yet: the mode is set by the config only.

## The canon and the control date

The skills say the same in a few lines: `skills/ask/SKILL.md` (and `codex/skills/ask/SKILL.md`) — a wait on a rule, a
window or a limit is a decision, not a status; `skills/wake-up/SKILL.md` and `skills/pre-compact/SKILL.md` — the
`Цель:` line of `focus.md`, and a wait is written there as a control date `Проверить: YYYY-MM-DD HH:MM — what` (the
dispatcher's `tasks` step brings the due control date back as its digest, `docs/tasks.md`).
