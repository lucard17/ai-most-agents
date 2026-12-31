# Launching an agent in one command (≤ 1 minute)

Starting a working session is one `aia up` call: a tmux tab, the home pin, the ai-most wake list, a task in the session's
inbox, and the pid/wrapper check — about ten seconds, no reading the environment first.

## The command

```
aia up <name> [--provider P] [--model M] [--cwd DIR] [--home DIR] [--dangerously-skip-permissions]
       [--wake [--relaunch on|warn|off]] [--task TEXT | --task-file FILE] [--dry] [--ephemeral]
       [-- <extra args for aia tab open>]
```

A session **with a role file** (an agent, a role in `agent_dirs`): `aia up <role> …` — the role file gives the directory;
the agent's manifest (`harnesses.claude.args`, `docs/agent.md`) gives its claude-harness flags; the provider is the
session's own — its recipe's, or `--provider P` at the start, else plain `claude`; `--cwd` is refused.

A session **without a role file**: give `--cwd DIR` (first start) or let it take the directory and the conversation from
its recipe (`aia up <name>` after a previous start).

What the call does, in this order:

1. **The tab** — `aia tab open` in the tmux session `agents` (resumes the session's conversation when there is one).
   The provider: `--provider P` records the desired launcher in the recipe when there is one (`providers.apply`; the files
   reconcile at the start — [`multi-provider.md`](multi-provider.md)); for a name without a recipe yet the alias goes to
   `tab open` for this start. `--dangerously-skip-permissions` adds the flag to the claude line (once). `--home DIR` pins
   the work home.
2. **The wrapper check** — waits for the session row and prints `aia: <name> is up, pid N, wrapper check passed`.
3. **The wake list** (`--wake`, also implied by `--relaunch`) — `aimost wake add <name> [--relaunch on|warn|off]`
   (default relaunch `warn`). A name already in the wake list is left alone and said so.
4. **The task** (`--task TEXT` or `--task-file FILE`) — `aimost inbox put <name> <text> --from <AIMOST_ROLE or aia> --kind
   message`: the session is woken by its inbox.

The session must have come up for steps 3–4; a failed `wake add` or task delivery exits 1 with a message (the tab is
already open). `--dry` prints the whole plan — tab args, wake, task — and changes nothing. Without the ai-most bridge
(`AIA_AIMOST=-` or no `aimost`) wake/task say so and exit 1. For a role of another harness (`mcode`, `codex`, `opencode`,
`pi`) `--provider`, `--cwd`, `--home` and `--dangerously-skip-permissions` do not apply (`--wake` is already true of it,
`--task`/`--task-file` are delivered after its window is up).

## Examples

```
# a new working session in a project folder with its own home, a provider and a brief file
aia up worker-1 --cwd ~/work/project --home ~/work/project/.work/worker-1 \
                --provider go --dangerously-skip-permissions --wake --task-file ~/task.md

# a role: just wake it, hand it the task
aia up ai-most-agents --wake --relaunch warn --task "check the inbox and report"

# preview
aia up worker-1 --cwd "$PWD" --home "$PWD/.work/worker-1" --wake --task "hello" --dry
```

After the command the session's own hooks take over: `/wake-up` reads its home's `context.md`; the inbox event with the
task wakes it. `aia up` of a live interactive name is refused (`already live`); a live background session is moved into a
tab (`claude stop`, then `tab open --resume`).

The despatcher puts wake/task lines into the inbox in order: the wake entry is what lets the dispatcher reach the role at
all; the task is an ordinary inbox event.

`Test: tests/test_sessions.py::Up::test_one_command_starts_the_tab_wake_and_task_from_a_directory`,
`tests/test_sessions.py::Up::test_a_task_file_is_read_and_delivered`,
`tests/test_sessions.py::Up::test_wake_leaves_an_existing_entry_alone`,
`tests/test_sessions.py::Up::test_wake_and_task_without_a_bridge_fail_loudly_after_the_start`,
`tests/test_sessions.py::Up::test_dry_prints_the_wizard_plan_and_changes_nothing`,
`tests/test_sessions.py::Up::test_cwd_is_refused_for_a_role_and_for_a_missing_directory`,
`tests/test_sessions.py::Up::test_provider_for_a_name_without_a_recipe_rides_to_tab_open`,
`tests/test_sessions.py::Up::test_skip_permissions_is_not_duplicated`.
