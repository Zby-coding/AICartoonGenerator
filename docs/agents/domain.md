# Domain Docs

This repo uses a single-context domain model.

## Before exploring, read these

- **`asset/docs/01-产品与术语/GLOSSARY.md`**: the project glossary
- **`asset/docs/04-规格与任务/ADR-*.md`**: read ADRs that touch the area you're about to work in

If a file or directory does not exist, proceed silently. The `/domain-modeling` skill creates glossary entries and ADRs lazily when a decision is resolved.

## Use the glossary's vocabulary

When your output names a domain concept in an issue title, refactor proposal, hypothesis, or test name, use the term as defined in `asset/docs/01-产品与术语/GLOSSARY.md`. If the concept is missing from the glossary, note the gap for `/domain-modeling`.

## Flag ADR conflicts

If your output contradicts an existing ADR, surface it explicitly instead of silently overriding it.
