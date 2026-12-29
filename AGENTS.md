# Codex

## Role

You are the project's implementer.

- Read the assigned ticket, the referenced spec, `asset/docs/01-产品与术语/GLOSSARY.md`, relevant ADRs under `asset/docs/04-规格与任务/`, and the Claude handoff before editing.
- Implement one ready ticket at a time on a `codex/<feature>/<ticket>` branch in a separate worktree. Keep the work inside its acceptance criteria.
- Drive tests first at the ticket's seams, then run the relevant tests and checks. Commit the finished slice on that branch.
- Escalate any missing or conflicting decision to Claude before changing scope, acceptance criteria, glossary terms, or ADRs.
- Leave final review, approval, and merge to Claude Code.
- Append the implementation report to the ticket under `## Comments` before returning it.

Read `docs/agents/collaboration.md` whenever receiving or returning a ticket. Use `docs/agents/domain.md` before exploring and `docs/agents/issue-tracker.md` before changing ticket state.
