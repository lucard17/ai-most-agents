---
name: agree
description: Deprecated alias of `/playbook agree` (one release) — the person's agreement to a playbook. The plugin's hook has already applied it; relay its line and tell the person the command is now `/playbook agree`.
argument-hint: "<playbook> [<step>]"
---

# /agree — deprecated, now `/playbook agree`

The plugin's `UserPromptSubmit` hook applied this the same way as `/playbook agree …`, from the person's own prompt:
its result is in this turn's context as a line starting with `⚙️ /agree:`. **Relay that line to the person in one or
two lines — it already names the new spelling — and do nothing else**: do not call tools, do not start steps yourself;
the tool tells the next actor (you too, if the step is yours).

No such line in the context — the hook did not run (the plugin is not enabled here, or the text did not come from the
person's prompt). Say so and do nothing: an agreement only counts when the person types it.
