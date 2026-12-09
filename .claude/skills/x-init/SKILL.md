---
name: x-init
description: Set up the .x/ AI workspace and the docs-first folders (docs/BRD, docs/plan-<id>, docs/decisions) in the current project, and git-ignore only .x/.tmp/ and .playwright-mcp/ (this project TRACKS .x/ in git so work resumes on any PC). Use when the user types /x-init or asks to prepare a project for the agent workflow.
---
# Initialize the project workspace

Work in the project root (the git root if there is one). Never overwrite a file that already exists — only add what is missing, then report what you created and what was already there.

## 1. Create `.x/`
```
.x/
├── README.md          (content below)
├── RESUME.md          (content below)
├── .status/status.md  "# Status\n\n| Plan | State | Updated | Note |\n|---|---|---|---|\n"
├── .task/tasks.md     "# Tasks\n\n## Now\n\n## Next\n\n## Done\n"
├── .plan/             drafts and scratch plans (final plans go to docs/plan-<id>/)
├── .memory/facts.md   "# Project facts\n\nConventions, gotchas and decisions learned while working. One bullet each, newest first.\n"
├── .test/             test run notes, UI verification notes
├── .data/             sample data and fixtures for local testing
└── .ai-suggest-me/    ideas Claude found but did not act on, for the user to decide
```

`.x/README.md`:
```markdown
# .x — AI workspace (tracked in git; only .x/.tmp/ is ignored)
Working state for Claude sessions in this project, kept in files so any session (or PC) can pick up where the last one stopped.
- RESUME.md — read first: current goal, where work stopped, next steps.
- .status/ — state of each plan. .task/ — task checklist.
- .plan/ — drafts. Final plans live in docs/plan-<id>/.
- .memory/ — project facts learned while working.
- .test/ — test and UI verification notes. .data/ — local sample data.
- .ai-suggest-me/ — suggestions waiting for the user's decision.
Update with /checkpoint. Resume with /resume.
```

`.x/RESUME.md`:
```markdown
# Resume
_Last updated: <date> by /checkpoint_

## Current goal
(none yet)

## Where it stopped

## Next steps
1.

## Open questions for the user

## How to verify
```

## 2. Create docs-first folders (only if missing)
- `docs/BRD/README.md` — "# Business requirements\n\nOne file per requirement area. Plans in docs/plan-<id>/ link back here.\n"
- `docs/decisions/README.md` — "# Decisions\n\nOne file per decision: `NNNN-short-title.md` with Context, Decision, Consequences.\n"

## 3. Git-ignore
This project keeps `.x/` **in git** so another PC can resume. Append only these lines to `.gitignore` if missing:
```
# AI workspace scratch (not shared)
.x/.tmp/
.playwright-mcp/
```
## 4. Report
List what was created, what already existed, and suggest `/plan-new <id> <title>` as the next step.
