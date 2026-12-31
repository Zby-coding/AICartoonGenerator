# Issue tracker: Local Markdown

Specs and implementation tickets live in local Markdown files.

| Scope | Spec | Ticket |
| --- | --- | --- |
| Feature | `.scratch/<feature>/spec.md` | `.scratch/<feature>/issues/<NN>-<slug>.md` |
| Release | `asset/docs/04-规格与任务/P<major>.<minor>-SPEC.md` | `asset/docs/04-规格与任务/P<major>.<minor>任务卡/<NN>-<slug>.md` |

## Conventions

- Use one file per ticket, numbered from `01` within each feature or release.
- Record exactly one status line before the first `##` heading. Use `Status:` or `**Status:**` followed by the current status. See `triage-labels.md` for the five triage labels.
- Append comments, implementation reports and review records under `## Comments` in the original ticket.
- Follow `docs/agents/collaboration.md` for handoff, review and merge.

## When a skill says "publish to the issue tracker"

Use `.scratch/` by default. When an existing release spec covers the work, publish tickets in that release's matching `任务卡` directory. Create the selected directory as needed.

## When a skill says "fetch the relevant ticket"

Read the referenced path. Resolve a ticket number within the specified feature or release.

## Wayfinding operations

Used by `/wayfinder`. The **map** is a file with one **child** file per ticket.

- **Map**: `.scratch/<effort>/map.md` (the Notes / Decisions-so-far / Fog body).
- **Child ticket**: `.scratch/<effort>/issues/NN-<slug>.md`, numbered from `01`, with the question in the body. A `Type:` line records the ticket type (`research`/`prototype`/`grilling`/`task`); a `Status:` line records `claimed`/`resolved`.
- **Blocking**: a `Blocked by: NN, NN` line near the top. A ticket is unblocked when every file it lists is `resolved`.
- **Frontier**: scan `.scratch/<effort>/issues/` for files that are open, unblocked, and unclaimed; first by number wins.
- **Claim**: set `Status: claimed` and save before any work.
- **Resolve**: append the answer under an `## Answer` heading, set `Status: resolved`, then append a context pointer (gist + link) to the map's Decisions-so-far in `map.md`.
