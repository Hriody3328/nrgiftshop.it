# .x — AI workspace (tracked in git; .x/.tmp/ is ignored)
Working state for Claude sessions in this project, kept in files so any session (or PC) can pick up where the last one stopped.
- RESUME.md — read first: current goal, where work stopped, next steps.
- .status/ — state of each plan. .task/ — task checklist.
- .plan/ — drafts. Final plans live in docs/plan-<id>/.
- .memory/ — ALL Claude memory for this project (facts.md + one file per memory, index in MEMORY.md). The global ~/.claude memory folder is not used.
- .tmp/ — scratch files and temporary output (git-ignored). Use instead of any system temp/scratchpad folder.
- .artifacts/ — pages/HTML/diagrams Claude makes for this project (local files, never published).
- .test/ — test and UI verification notes. .data/ — local sample data.
- .ai-suggest-me/ — suggestions waiting for the user's decision.
Update with /checkpoint. Resume with /resume.
