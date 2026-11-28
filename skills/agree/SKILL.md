---
name: agree
description: The person's agreement to an agreed plan (`/agree <plan>`), the person's ok of their own step or the go for a Confirm step (`/agree <plan> <step>`). The plugin's hook has already applied it before this turn; relay its line. Only the person types it.
argument-hint: "<plan> [<step>]"
---

# /agree — the person agrees to a plan, or gives the ok / the go of a step

The plugin's `UserPromptSubmit` hook has already done it, from the person's own prompt: its result is in this turn's
context as a line starting with `⚙️ /agree:`. **Relay that line to the person in one or two lines and do nothing else**
— do not call tools, do not start steps yourself: the tool tells the next actor (you too, if the step is yours).

No such line in the context — the hook did not run (the plugin is not enabled here, or the text did not come from the
person's prompt). Say so and do nothing: an agreement only counts when the person types it.
