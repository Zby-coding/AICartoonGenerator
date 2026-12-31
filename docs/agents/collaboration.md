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

- `- Branch: codex/<module>/<NN>-<action>` and `- Commit: <40-hex implementation SHA>` on separate lines, each exactly once. Each line contains just that field and its value. Separate Chinese fields such as `分支：` and `实现提交：` are also accepted. The report commit must have that round's implementation as its sole parent and only append to the original card. The same rules apply when supplying a missing report. Historical review records retain their existing format.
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

- Before coding, split independent features into separately verifiable tickets. Start each from the latest clean `master` in a fresh `codex/<module>/<NN>-<action>` branch and worktree. Claude keeps its own worktree on the base branch.
- One implementer owns a ticket at a time. Ticket comments and commits are the shared state; agents do not rely on chat context carried between harnesses.

## Local automation

### Single-machine controller (V1.0)

Run from a repository root on macOS or Windows with Git and Python 3.10+ (standard library). Put the configured Codex and Claude CLIs on PATH and authenticate them for live work. Publishing and historical CI verification also need access to `origin` and an authenticated GitHub CLI. Use one controller and one state directory per repository across linked worktrees.

Define a shell function for the current terminal on macOS

```sh
agent() { python3 -B -X utf8 scripts/agent.py "$@"; }
```

Or use Windows PowerShell

```powershell
function agent { python -B -X utf8 scripts/agent.py @args }
```

Commit the spec and cards to the target branch first. Substitute your own paths and use `python3` instead of `python` in commands and `Checks` if needed. A selector can be a single card, its directory or its spec (`spec.md` or `P9.5-SPEC.md`).

```sh
agent check .scratch/project/issues
agent run .scratch/project/issues/01-create-backup.md --max-rounds 3
agent check "asset/docs/04-规格与任务/P9.5任务卡/02-restore-backup.md"
agent run "asset/docs/04-规格与任务/P9.5任务卡"
```

`check` reads committed cards at the local branch tip (`--base-ref master` by default), checks existing claims, dependencies, environment and delivery evidence, and may query remote refs and CI. It leaves execution state untouched. `run` claims work, starts isolated worktrees, runs independent checks and requests read-only review. Read the JSON on stdout and progress on stderr. Use the returned `id` for `BATCH` below. Omitting it selects the latest batch.

| Command | Effect |
| --- | --- |
| `agent status BATCH` | Read counts, phases, owners, resources, elapsed time and waiting reasons, including from a linked checkout. |
| `agent pause BATCH` | Stop new claims while current stages reach a checkpoint. |
| `agent stop BATCH` | End scheduling and retain in-flight ownership and evidence for inspection. |
| `agent resume BATCH` | Reconcile paused or interrupted work, recheck prerequisites and poll outstanding CI. |
| `agent retry BATCH` | Retry only recoverable failures, including confirmed CI failures and failed cleanup, and start dependents newly unblocked by those repairs. No failures means no scheduling. Use `resume` to restart a paused or stopped batch or advance unrelated work. |
| `agent report BATCH` | Regenerate `result.json` and `report.md` from the saved records. |

### Cards and authority

Keep the [five triage labels](triage-labels.md) in `Status` (`needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`). Only `ready-for-agent` admits new automated work. Use one field per line before the first second-level heading. Give new cards, including release cards, explicit `Module` and `Action` values in lowercase business terms. These override the directory and filename defaults. Existing cards whose filename already names the action may keep that slug without adding `Action`. Directory-derived version names such as `p24` are for compatibility only. For example, this sample `09-verify-workflow.md` produces `codex/agent/09-verify-workflow`.

```markdown
Status: ready-for-agent
Module: agent
Action: verify-workflow
Blocked by: 04 AND 08
Files: ["verify/test_agent_acceptance.py"]
Checks: [["git","diff","--check"],["python","-B","-X","utf8","-m","unittest","verify.test_agent_acceptance"]]
Platform: any
Publish: false

## Acceptance

Using only local Git and fake CLIs, verify that resuming twice after a push does not merge or push again.

## Comments
```

Use `None` or `无` for an independent card. Numbers are local to the directory. Ranges, `AND`, `OR` and parentheses work together, e.g. `01..03 AND (04 OR 05)`. Higher numeric `Priority` wins, followed by downstream impact, rework, waiting time and lower number. Resolve missing references, cycles, conflicting headers or ambiguous ownership with Claude.

Confirm the repository, target branch, selected cards, executable checks, permitted models, costs and actions with the user. Review the pinned `Checks` arrays as executable commands. Each runs directly in the task worktree. An implementation report alone cannot satisfy a check. The controller runs Codex with `--approve-for-me`, requests Claude review in plan mode and preserves the worktree if approvals are unavailable.

The default run stops at an approved handoff. Only for an authorized batch, preview with `agent check .scratch/project/issues --publish` and start or extend the same selection with `agent run .scratch/project/issues --publish`. This authorizes Claude to integrate, merge, push, verify CI and clean the exact remote task ref. Keep the target checkout clean and synchronized with `origin`. A card can narrow this grant with `Publish: false` or `Authorization: review-only`, including on the first line after a UTF-8 BOM. A JSON `publish` field grants nothing. For cards eligible for publication, preflight also checks the configured `gh` executable and release model authorization.

### Trusted configuration and resources

All eight commands accept `--state-dir DIR`. The default is the primary checkout's sibling `<repo>-agent-state`. Keep state and local configuration outside every worktree. `check` and `run` overlay the committed [project settings](../../scripts/agent.json) with `DIR/config.json` or the explicit `--config FILE`. Only trusted local JSON supplies executable prefixes (`commands.codex`, `commands.claude`, `commands.gh`), `allowedModels` and `resources`. The batch records its effective configuration. Keep credentials in the CLIs' own stores.

```json
{
  "commands": {"codex": ["codex"], "claude": ["claude"], "gh": ["gh"]},
  "resources": ["gpu:0", "port:8189", "output:shared-build"],
  "concurrency": {"implementation": 2, "review": 2, "test": 2},
  "timeouts": {"implementation": 1800, "review": 900, "test": 600, "release": 900},
  "technicalRetries": 3,
  "retryDelay": 1,
  "requiredCI": ["check"],
  "budget": {"task_tokens": 50000, "batch_usd": 20}
}
```

- Model and effort precedence is card `Model` / `Effort`, then role (`models.implementation`, `models.review`, `models.release`), `models.default`, then CLI defaults. Role objects use `model` and `effort`. Every explicit model ID, including a project default, must be in local `allowedModels`. Without that list only the CLI's inherited model is available. Local wrappers must preserve approval and sandbox policy. Do not set a model in a command prefix: `--model`, `--model=…`, `-m`, `--fallback-model` and `-c model=…` overrides are rejected.
- Timeouts and retry delays use seconds. Technical failures have up to three retries with exponential backoff. Valid decisions alone count toward review rounds. Progress allows extensions at 3, 5, 7 and 9 up to 10. `--max-rounds` overrides `review.maxRounds` within 1–10. Repeated unresolved findings go to Claude.
- `Files` serializes overlapping implementation paths. Use repository-relative paths. Separators, case and relative components are normalized, so `src/app.py` and `./src/app.py` share one lock.
- For checks sharing a GPU, fixed port and build directory, put `Resources: ["gpu:0","port:8189","output:shared-build"]` in each applicable header. Declare only the resources used and register each exact name in local `resources`, including ports and directories. An omitted inventory is empty. Cards without resource requirements can proceed.
- Implementation and independent checks both reserve declared non-GPU resources, including fixed ports and shared output directories. Only independent checks reserve `gpu:*`. Codex must leave checks that require extra resources to the controller. The controller cannot discover undeclared resources. Checks own browser isolation and dynamic ports, as in [p22_smoke.py](../../frontend/tests/p22_smoke.py) and [local_worker(port=0)](../../frontend/tests/p22_batch.py).

### Completion, recovery and evidence

Inspect `tasks[path].phase`, `reason`, `error`, `checkpoint` and `intent`. The single-card compatibility field `status: approved` covers both an approved handoff and delivery. Only `phase: done` with verified delivery unlocks dependents.

- `waiting`, `blocked`, `environment`, `manual` or `existing` identify a dependency, invalid card, missing prerequisite, evidence requiring Claude or another owning batch. Follow `batch_id` for existing claims. Restore missing tools and resume. Old `done` cards and Chinese reviews without a round number require a verifiable parent, approval-only tree and matching remote CI. Incomplete historical evidence stays with Claude.
- After interruption, check the recorded node, PID and process group or Windows Job, branch, worktree and logs. Keep ownership while processes are live or unverifiable. If an exited command's SHA, working directory or arguments conflict with its checkpoint, only that card goes to `manual`. Preserve its intent, logs, worktree and any publication hold for Claude. Independent cards can continue.
- Resume reuses committed work, requests a missing report, verifies the exact appended review and reconciles local and remote refs before repeating any publishing action. At `approved`, mainline changes require integration, independent checks and another review of the new SHA. Publishing serializes per target through `ci`. `requiredCI` lists workflow names or paths for the exact push.
- Before unlocking dependents, `resume` checks the latest handoff, mainline commit and remote CI even for `done`. A temporary Git query failure holds publication and dependents without discarding the grant or cleanup checkpoint. Repeated history lookup failures preserve any pending repair action and the last verified CI failure for that merge. While the phase is `ci`, this evidence alone cannot start a repair. Restore access and resume to recheck CI. A different delivery does not inherit the old grant. Successful implementation and cleanup are not repeated.
- Publication preflight looks for the latest verifiable mainline delivery across feature and release directories, even with empty state. Ordinary commits without an approval are not deliveries. This lookup grants no authority over other cards. Pending, failed or unverifiable CI blocks unrelated releases to the same target. See `mainline_pending` in JSON and the card, SHA and reason in `report.md`. Independent implementation may continue. Restore access and run `agent resume BATCH` to recheck.
- Supplementary evidence after approval does not replace the delivery SHA. Append one nonempty `## Implementation Report` under `## Comments` per single-parent, card-only commit. Start the heading on a new line. Leave the original bytes and approval intact and do not add a verdict. The controller checks CI on the original delivery. If that CI fails, `agent retry BATCH` verifies the original approval and merge, then starts the authorized repair from the latest mainline with the reports intact. If the history lookup times out, restore access and run `agent resume BATCH` before retrying. Altered or ambiguous history blocks publication.
- For confirmed CI failures (`reopened`), `retry` admits one authorized repair at a time. It filters by completed dependencies before sorting by card number within a batch. After taking the mainline lock it rechecks that card's CI before preparing a repair. A green rerun needs no repair. Missing, running or inconclusive checks keep the hold. The same lock applies across batches.
- If state was lost or `resume` found a newer failed delivery, obtain explicit authorization and run `agent run CARD --publish` for the original single-card selection, then `agent retry BATCH`. The grant pins the verified handoff for that card, not other cards. The branch, original card content and publication permission must still match. A read-only check never creates a repair worktree.
- Repair requires a synchronized clean mainline and verifiable refs. A missing task branch can be recreated from the verified handoff. Never take over an occupied path or branch. Retries reuse only the batch's recorded tree after checking repository, branch, HEAD and cleanliness. Leave uncertain ownership or moved refs for Claude.
- For `failed`, inspect `failures`, attempts and `next_retry`. For `done` with `cleanup: failed`, inspect the remote ref before retrying cleanup. Each delivery permits one cleanup call plus `technicalRetries` retries. For older checkpoints without `cleanup_attempts`, count each recorded cleanup call once for the same merge SHA. CI polling and interruption do not reset the count. Exhausted cleanup stays `done` with `cleanup: manual`. Escalate exhausted retries, stalled repairs and ownership conflicts to Claude.
- A `budget` pause persists across ordinary resumes. Limits use `task_tokens`, `batch_tokens`, `task_usd` or `batch_usd`. With user approval, run `agent resume BATCH --config FILE` with an explicit batch ID and a repository-external JSON file such as `{"budget":{"batch_usd":30}}`. This only raises limits already reached. It retains all usage and does not reload commands, publication authority or other settings. Work stays paused until every triggered limit exceeds usage.

The state directory holds `state.sqlite3`, `worktrees/` and `BATCH/{result.json,report.md}`. Follow `tasks[path].logs` to each invocation's JSON metadata, prompt if present, stdout and separate stderr. Compare `checks` (SHA, argv, code, seconds and log), `history`, `reviewed_commit`, `head_commit`, `merge_commit` and `ci.checks` (run ID, attempt and result). Before scheduling any new work, recovery reconciles exited commands across the batch and reads their verified stdout if usage was not saved. Usage is grouped by role and counted once per call ID. Missing token or cost measurements appear as unknown.

### Machine-level video recovery

Wan and H3 use a separate machine-wide worker lock across worktrees and services. A lost ComfyUI response may leave `/tmp/manai-video-worker.pending` on macOS or `%PROGRAMDATA%\ManAI\video-worker.pending` on Windows. Read the recorded PID, port, `client_id`, workflow and `prompt_id` when available. Confirm the original process has stopped and check the corresponding ComfyUI queue and history. Keep the marker while submission or execution is uncertain. Once verified idle, substitute the exact recorded client ID and run from the repository root, then resume the batch.

```sh
python -B -X utf8 -c "from backend.manai.batch_lock import clear_verified_video; clear_verified_video('CLIENT_ID')"
```

### Offline verification

Use the same Python interpreter as your wrapper. The acceptance suite uses disposable Git repositories, local bare remotes, fake CLIs and simulated CI. The full suite also tests process recovery and video locking.

```sh
python -B -X utf8 -m unittest verify.test_agent_acceptance
python -B -X utf8 -m unittest discover -s verify -p "test_agent*.py" -v
```

[CI](../../.github/workflows/check.yml) runs the standard-library suite on macOS and Windows with Python 3.10. Windows requires every [PowerShell regression](../../verify/test_agent_loop.py) to pass. macOS reports them as skipped. Verify real releases against actual remote CI and measure real media with the specified hardware and inputs separately under [ADR-0001](../../asset/docs/04-规格与任务/ADR-0001-检查入口与CI.md). The web panel, advanced context and cost features belong to V1.1, multi-machine scheduling to V2.0.

### Legacy Windows PowerShell entry

After committing a ticket containing `Status: ready-for-agent` to the base branch (default `master`), run this command from the repository root:

```powershell
powershell -ExecutionPolicy Bypass -File scripts/agent-loop.ps1 `
  -Ticket .scratch/<feature>/issues/<NN>-<slug>.md -BaseRef master -MaxRounds 3
```

Tickets published under `asset/docs/<section>/P<major>.<minor>任务卡/<NN>-<slug>.md` are also accepted. This script replaces the manual `/handoff` path for self-contained tickets, so the ticket must carry its required checks and any open questions before the loop starts.

The script creates `codex/<feature>/<NN>-<slug>` in the sibling `<repo>-worktrees` directory. Use this legacy entry only in a trusted environment authorized for its `codex exec --sandbox danger-full-access` invocation. It asks Claude to review the committed branch without editing and returns blocking findings to Codex until Claude outputs `AGENT_LOOP_VERDICT: APPROVED`. A missing, conflicting, or malformed verdict fails the run. Codex may only append implementation reports under `## Comments`; the base ticket remains the authoritative specification, and Claude's verdict is appended and committed to the ticket.

Prompts, agent output, reviews, and `result.json` are stored under `<repo>-worktrees/agent-logs/`. The default limit is three rounds (`-MaxRounds`). The script stops at approval; it never merges, pushes or deletes branches. Failures keep the branch, worktree and logs for inspection; a new run refuses to reuse them.

## Claude release and cleanup

1. With authorization, verify the base is unchanged and the task tip is the approved handoff SHA (`head_commit`). Its sole parent must be the reviewed SHA (`reviewed_commit`); inspect their diff for **only** the appended review record. Re-review any other changes. Merge that exact handoff into clean `master` and push `master` without force.
2. Wait for required CI on the pushed commit to pass. Refresh remote refs and verify `origin/master` contains both SHAs with `git merge-base --is-ancestor`. Confirm the exact remote task ref still points to `head_commit`. If absent, skip it; never publish a branch just to delete it.
3. Delete only that task ref using `git push --force-with-lease=<full-task-ref>:<head_commit> origin :<full-task-ref>` where the full ref is `refs/heads/codex/<feature>/<NN>-<slug>`. Verify absence afterward. On any failure or mismatch stop, retain local work and report it. Never delete the repository, a mainline or another branch.
