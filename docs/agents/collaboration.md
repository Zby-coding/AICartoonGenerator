# Claude Code + Codex Collaboration

## Authority

Claude Code owns problem framing, decisions, spec and ticket publication, final review, merge, push and remote task branch cleanup.

Codex owns implementation, tests, commits on the assigned branch, and reporting evidence.

The user resolves product priorities and any decision Claude explicitly escalates.

## Handoff

Claude starts a ticket handoff with `/handoff "Codex implements <ticket>; ..."` and gives the resulting path to Codex. The handoff references the ticket and spec instead of copying them.

Each handoff gives:

- ticket path and acceptance criteria
- fixed base commit and requested branch name
- relevant specs, glossary terms, ADRs, and open questions
- required checks

Every round, Codex commits a fresh `## Implementation Report` under the ticket's `## Comments` with:

- branch and commit
- changed files
- commands run and exact results
- deviations, risks, and open questions

Include each of these single-line bullets once (English or Chinese label, `:` or `：`). The script checks the new report for nonempty evidence; Claude checks its substance.

- Minimality: (`最小实现`) What was reused and why the change is necessary. Keep tests, validation and readability; no unrelated cleanup, new abstractions or dependencies without need.
- Documentation: (`文档`) Link the committed usage and verification notes. Update existing user docs for behavior changes; for internal work, the ticket itself may document how to use and verify the change.
- Media: (`音视频`) For video or audio generation, composition or export, compare actual before/after timings and quality with the same inputs, parameters and hardware. Separate generation, voice and export where applicable. Check picture, sound, subtitles and sync as relevant. Explain trade-offs; never buy speed by lowering quality or claim simulated tests as measurements. For inapplicable checks give a reason, e.g. `N/A — docs only`.

## Review loop

1. Claude reviews the fixed implementation SHA read-only with `/code-review <fixed-point>` against the ticket or spec. Require Standards and Spec to pass: check necessity, reuse, least code and smallest readable diff (not a line quota), committed docs and the media evidence above.
2. Record the reviewed SHA and Claude's `Verdict: APPROVED` or `Verdict: CHANGES REQUESTED` under `## Comments` in a separate commit, with blocking findings when changes are requested.
3. Codex fixes only the requested findings on the same branch, reruns the checks, commits, and appends a follow-up report.
4. Claude reviews each revision before deciding whether to merge.

## Workspace boundary

- Before coding, split independent features into separately verifiable tickets. Start each from the latest clean `master` in a fresh `codex/<feature>/<NN>-<slug>` branch and worktree. Claude keeps its own worktree on the base branch.
- One implementer owns a ticket at a time. Ticket comments and commits are the shared state; agents do not rely on chat context carried between harnesses.

## Local automation

After committing a ticket containing `Status: ready-for-agent` to the base branch (default `master`), run this command from the repository root:

```powershell
powershell -ExecutionPolicy Bypass -File scripts/agent-loop.ps1 `
  -Ticket .scratch/<feature>/issues/<NN>-<slug>.md
```

Tickets published under `asset/docs/<section>/P<major>.<minor>任务卡/<NN>-<slug>.md` are also accepted. This script replaces the manual `/handoff` path for self-contained tickets, so the ticket must carry its required checks and any open questions before the loop starts.

The script creates `codex/<feature>/<NN>-<slug>` in the sibling `<repo>-worktrees` directory. It runs Codex with `codex exec`, asks Claude to review the committed branch without editing, and returns blocking findings to Codex until Claude outputs `AGENT_LOOP_VERDICT: APPROVED`. A missing, conflicting, or malformed verdict fails the run. Codex may only append implementation reports under `## Comments`; the base ticket remains the authoritative specification, and Claude's verdict is appended and committed to the ticket.

Prompts, agent output, reviews, and `result.json` are stored under `<repo>-worktrees/agent-logs/`. The default limit is three rounds (`-MaxRounds`). The script stops at approval; it never merges, pushes or deletes branches. Failures keep the branch, worktree and logs for inspection; a new run refuses to reuse them.

## Claude release and cleanup

1. With authorization, verify the base is unchanged and the task tip is the approved handoff SHA (`head_commit`). Its sole parent must be the reviewed SHA (`reviewed_commit`); inspect their diff for **only** the appended review record. Re-review any other changes. Merge that exact handoff into clean `master` and push `master` without force.
2. Wait for required CI on the pushed commit to pass. Refresh remote refs and verify `origin/master` contains both SHAs with `git merge-base --is-ancestor`. Confirm the exact remote task ref still points to `head_commit`. If absent, skip it; never publish a branch just to delete it.
3. Delete only that task ref using `git push --force-with-lease=<full-task-ref>:<head_commit> origin :<full-task-ref>` where the full ref is `refs/heads/codex/<feature>/<NN>-<slug>`. Verify absence afterward. On any failure or mismatch stop, retain local work and report it. Never delete the repository, a mainline or another branch.
