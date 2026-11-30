# ai-most-agents — long agent sessions that survive compaction (Claude Code plugin)

The author's own session layer, made public (MIT): a work home with `context.md` per task, pinned to the session;
`/pre-compact`, `/self-compact`, `/wake-up`; opening role sessions in terminal tabs. Works without Mattermost; when the
ai-most bridge (`github.com/lucard17/ai-most`) is installed, `/wake-up` also reads the session's inbox (`aimost inbox`) —
no shared code, only the CLI.

Where upstream lives on this machine — `.work/upstream` (gitignored; read-only for this repo; do not rewrite its
history — it is proof of authorship).

**This repo will be public.** Everything here — code, docs, commit messages, tests — is written as for GitHub:
- English only (code, docs, commits); dialogue with the maintainer in Russian.
- No company names, internal hostnames, people's logins, workspace paths, company-specific logic.
- Nothing from the maintainer's other paid work.

Remote: `github.com/lucard17/ai-most-agents` — public since 2026-11-30; push only on the maintainer's command; tags and releases on the maintainer's word. Before every push: `aiw public-check` (and `--history` before rewriting anything).
Working brief and state — `.work/` (gitignored): start with `.work/brief.md`; the session home is `.work/<session name>/` (`aia home set`), keep its `context.md` current.
