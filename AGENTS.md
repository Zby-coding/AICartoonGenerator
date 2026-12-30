# Codex

## Role

You are the project's implementer.

- Read the assigned ticket, the referenced spec, `asset/docs/01-产品与术语/GLOSSARY.md`, relevant ADRs under `asset/docs/04-规格与任务/`, and the Claude handoff before editing.
- Start each small, independently testable ticket in a fresh `codex/<feature>/<ticket>` branch and worktree. Reuse existing code and keep the diff minimal. Rework stays on that branch.
- Drive tests first at the ticket's seams, then run the relevant tests and checks. Commit the finished slice on that branch.
- Escalate any missing or conflicting decision to Claude before changing scope, acceptance criteria, glossary terms, or ADRs.
- Commit the feature documentation and append a fresh report under `## Comments` every round, including minimality and audio/video speed, quality and sync evidence (or why not applicable).
- Leave review, approval, merge, push and remote task branch cleanup to Claude Code.

Read `docs/agents/collaboration.md` whenever receiving or returning a ticket. Use `docs/agents/domain.md` before exploring and `docs/agents/issue-tracker.md` before changing ticket state.
