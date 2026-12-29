# Claude Code + Codex Collaboration

## Authority

Claude Code owns problem framing, decisions, spec and ticket publication, final review, and merge approval.

Codex owns implementation, tests, commits on the assigned branch, and reporting evidence.

The user resolves product priorities and any decision Claude explicitly escalates.

## Handoff

Claude starts a ticket handoff with `/handoff "Codex implements <ticket>; ..."` and gives the resulting path to Codex. The handoff references the ticket and spec instead of copying them.

Each handoff gives:

- ticket path and acceptance criteria
- fixed base commit and requested branch name
- relevant specs, glossary terms, ADRs, and open questions
- required checks

Codex appends an `## Implementation Report` under the ticket's `## Comments` with:

- branch and commit
- changed files
- commands run and exact results
- deviations, risks, and open questions

## Review loop

1. Claude reviews the committed branch with `/code-review <fixed-point>` and names the ticket or spec as the Spec source.
2. Claude appends `Verdict: APPROVED` or `Verdict: CHANGES REQUESTED` to the ticket's `## Comments`, with blocking findings when changes are requested.
3. Codex fixes only the requested findings on the same branch, reruns the checks, commits, and appends a follow-up report.
4. Claude repeats until approved, then merges.

## Workspace boundary

- Codex works in its own git worktree and branch. Claude reads and reviews that branch while keeping its own worktree on the base branch.
- One implementer owns a ticket at a time. Ticket comments and commits are the shared state; agents do not rely on chat context carried between harnesses.

## Local automation

After committing a ticket containing `Status: ready-for-agent` to the base branch (default `master`), run this command from the repository root:

```powershell
powershell -ExecutionPolicy Bypass -File scripts/agent-loop.ps1 `
  -Ticket .scratch/<feature>/issues/<NN>-<slug>.md
```

Tickets published under `asset/docs/<section>/P<major>.<minor>任务卡/<NN>-<slug>.md` are also accepted. This script replaces the manual `/handoff` path for self-contained tickets, so the ticket must carry its required checks and any open questions before the loop starts.

The script creates `codex/<feature>/<NN>-<slug>` in the sibling `<repo>-worktrees` directory. It runs Codex with `codex exec`, asks Claude to review the committed branch without editing, and returns blocking findings to Codex until Claude outputs `AGENT_LOOP_VERDICT: APPROVED`. A missing, conflicting, or malformed verdict fails the run. Codex may only append implementation reports under `## Comments`; the base ticket remains the authoritative specification, and Claude's verdict is appended and committed to the ticket.

Prompts, agent output, reviews, and `result.json` are stored under `<repo>-worktrees/agent-logs/`. The default limit is three implementation/review rounds and can be changed with `-MaxRounds`. The script stops after approval and never merges; merge remains an explicit Claude/user step. Failed runs keep their branch and worktree for inspection, so the next attempt for the same ticket fails until that branch and worktree are inspected and removed.
