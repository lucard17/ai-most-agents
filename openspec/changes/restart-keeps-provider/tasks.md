## 1. The return program
- [ ] 1.1 One function `restart.return_program(cfg, pid, rec)` → program or refusal; `return_command` uses it; `role_launch` no longer called on a return.
- [ ] 1.2 Refusal text with variable names only; `/self-restart` and `aia restart run` print it and do nothing.
- [ ] 1.3 Recipe: `launcher` editable (`aia recipe set <name> launcher <program>|claude`), PATH check; `apply` honours it.

## 2. The warning
- [ ] 2.1 SessionStart: compare role `launch:` program with the process; one line per session id (state file); silent when the recipe has the person's `launcher`.

## 3. Checks
- [ ] 3.1 Tests: the 06.12 case; AIA_LAUNCHER; unnamed provider refused (value never printed); person's launcher wins; warning once.
- [ ] 3.2 Mutations: role launch used on return; AIA_LAUNCHER ignored; base URL ignored (plain claude on a provider); refusal prints the value; recipe launcher ignored; warning every start.
- [ ] 3.3 Retarget existing restart/recipe mutations whose text changed; full suite green; README and skills/self-restart mention AIA_LAUNCHER.
