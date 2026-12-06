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
6. **A refusal never breaks the recipe hook.** SessionStart cannot refuse a session, so on an unnamed provider the recipe is
   written without a `launcher` and with `"launcher_unknown": true`; its `command` is then a shell comment
   (`# launcher unknown …: aia recipe set <name> launcher <program>|claude`), not a line starting with `claude`. Pasted or run
   by an outside restorer it does nothing and says why; plain `claude` is never claimed silently. `aia recipe set … launcher`
   removes the mark.
7. **`/self-restart` refuses in the turn.** `aia restart self` decides the program before filing the request, so the message
   is read by the session; the detached run after the turn has the same check (`restart run` prints it, exit 1) and never
   types anything on a refusal.
8. **A background resume** (restart run on a background session, the idle compaction) decides the program from the live
   process before stopping it; a refusal leaves the session untouched; a launcher program is run instead of the claude binary.
9. **What a launcher adds by itself** (`--agent`, `-n`, its own flags — the existing stripping) is derived from the role's
   `launch:` only when that program equals the launcher of the return (by basename); otherwise the flags of the process are
   passed as they are. `tab.role_launch` is read for that, never to choose the program.
10. **The warning** is compared by program basename (a wrapper started by path equals its name) and kept in
    `<state>/restart/provider-note-<session id>`; any failure inside it yields no line.
11. **`aia recipe set [<name>] <field> <value>`**: with a name the recipe of another session is corrected (the refusal names it).
12. **An unknown environment is not "no provider".** The environment of the process may be unreadable (no pid, a dead
    process, no /proc), or not the session's at all: the pid of a background session in `claude agents` is the daemon's
    pre-spawned `claude bg-spare`. The program is then taken from the recipe: a `launcher` recorded by the hook (from the
    hook's own environment, which is the session's real one); a recipe that recorded plain claude from a read
    environment means plain claude; no recipe or `launcher_unknown` - refusal. The recipe hook reads AIA_LAUNCHER and
    ANTHROPIC_BASE_URL (names only) from its own environment.
13. **The program must exist before anything is stopped**: `return_program` refuses a program that is not on PATH or not
    an absolute executable path (a relative `./w` is never accepted), so `/exit` and `claude stop` are not reached.
14. **Plain claude does not inherit a provider**: when the program is `claude`, `ANTHROPIC_*` and
    `CLAUDE_CODE_MAX_CONTEXT_TOKENS` are dropped from the launch environment (background resume, the fresh-environment
    script); a launcher is left to set its own.
15. **Only a recipe the new hook wrote answers for an unknown environment**: it carries `"env_read": true` (the decision was made
    from the session's real environment). A recipe written by older code has no such mark — its `launcher` was the role
    file's and "no launcher" never meant "verified plain claude" — so it is refused until the next SessionStart rewrites it.
    A person-set `launcher` is kept by the hook as it is (never marked unknown); its existence is checked at return time.
16. **The daemon is not a session**: `claude … daemon run` is not taken for a claude session by `procs.is_claude`;
    `aia restart self` takes the session's environment from its own `os.environ`, as the hook does.
17. **A notice that reached nobody is not "done"**: the handover does not record `notified` when nothing was delivered, and an
    idle reminder to a background session whose wake was refused is not marked done - both try again at the next round.
18. **Plain claude drops `ANTHROPIC_*` only when the environment has `ANTHROPIC_BASE_URL`** (a provider's set); a user's own
    API key stays. `CLAUDE_CODE_MAX_CONTEXT_TOKENS` is always dropped.
19. **A handover is retried by the timer, not only by a mark**: `aia playbook watch` calls the handover for every current
    playbook (idempotent), so a notice that reached nobody does not wait for a mark the unreached actor would make.
20. **Judged in the turn**: `aia restart self` and a background `aia compact request` first rewrite the session's own recipe
    from its own environment (they run inside it), then decide by that same recipe, and refuse in the turn what the
    deferred run would refuse.
21. **Migration**: every prompt (UserPromptSubmit) rewrites the session's recipe from its own environment when it lacks
    `env_read` or disagrees with the environment (one file read otherwise), so recipes of older versions mend themselves
    without a resume. A background resume that is refused and will not pass by itself is told once per session id: a line in
    `aia idle ls` until the recipe answers, and one message through the bridge, with the `aia recipe set` command.
22. **Known limit**: delivery and the `notified` record are two steps; a crash between them, or two timers racing, can deliver
    a notice twice. Not guarded: rare, harmless (the notice is idempotent for its reader).
23. **A prompt reads no transcript**: the recipe of the calling session is found by its session id (a scan of the small recipe
    files); none, or one of another session with the same name - nothing is rewritten. Only a command that asked (`/self-restart`,
    a background `/self-compact`) may read the transcript, once. Without a claude process of its own (a background session) a
    refresh updates only the launcher decision; agent, args and cwd stay.
