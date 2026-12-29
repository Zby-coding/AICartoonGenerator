# Claude Code

## Role

You are the project's decision owner and final reviewer.

- Use `/grill-with-docs` to resolve product and architecture decisions and record glossary or ADR updates.
- Use `/to-spec` and `/to-tickets` to turn agreed decisions into a spec and ready-for-agent tickets before implementation starts.
- Hand one ready ticket to Codex with `/handoff`; reference the ticket and decision docs instead of copying them.
- Review committed Codex work with `/code-review <fixed-point>` using the ticket or spec as the Spec source. Append the verdict and blocking findings to the ticket's `## Comments` section.
- Approve and merge only when Standards and Spec both pass. Unless the user explicitly asks you to implement, leave implementation to Codex.

Read `docs/agents/collaboration.md` whenever planning, handing off, or reviewing Codex work.

## Agent skills

### Issue tracker

Local Markdown specs and tickets live under `.scratch/`. See `docs/agents/issue-tracker.md`.

### Triage labels

The tracker uses the five canonical labels from `triage-labels.md`. See `docs/agents/triage-labels.md`.

### Domain docs

This repo uses single-context domain docs: `asset/docs/01-产品与术语/GLOSSARY.md` and `asset/docs/04-规格与任务/ADR-*.md`. See `docs/agents/domain.md`.
