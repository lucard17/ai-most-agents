# Design: restart-keeps-provider

## The case

06.12: role role-a had run since 03.12 as `claude --agent role-a --model sonnet` (subscription; the transcript
answers as claude-sonnet-5-5). Its role file says `launch: …/wrapper-x …`. `/self-restart` → `return_command` →
`tab.role_launch` → wrapper-x → its provider decision → another provider. Same fork for three more roles.

## Decisions

1. **The live process is the truth of "how it runs now"**, the recipe is the truth of "what the person decided", the role
   file is the truth of "how to start from nothing". Order on a return: recipe `launcher` if the person set it →
   `AIA_LAUNCHER` of the process → plain `claude` when the process has no `ANTHROPIC_BASE_URL` → refuse.
2. **`AIA_LAUNCHER` over guessing by URL.** A provider's URL does not name the program that set it up (two wrappers can
   point at one URL, one wrapper can choose between providers per start); only the wrapper knows its own name. A wrapper
   that chooses a provider per start (wrapper-x) should export the name of the program it finally execs (wrapper-go,
   wrapper-local), so a return keeps the provider the session actually has.
3. **Refuse rather than switch.** A restart that changes the provider changes the model, its window and its cost — a
   decision of the person. Refusal names the fix; the person decides once, and the recipe remembers.
4. **The recipe field `launcher` becomes editable** (`aia recipe set <name> launcher <program>|claude`), like `cwd` and
   `agent`; `claude` means plain claude. A program not on PATH is refused at `set`.
5. **One function for every return path**: `restart` (interactive and background), the recipe written at SessionStart,
   and the idle compaction's resume of a background session all take the program from the same function.
