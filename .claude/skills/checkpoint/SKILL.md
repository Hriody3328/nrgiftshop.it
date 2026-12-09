---
name: checkpoint
description: Save the current working state into the project's .x/ workspace (RESUME.md, status, tasks, facts) so a later session or another PC can continue. Use when the user types /checkpoint, before /clear, at the end of a work session, or after finishing a plan step.
---
# Save a checkpoint

If `.x/` does not exist, run the `x-init` steps first.

Update these files. Keep each one short and current — replace stale content, do not append endless history.

1. **`.x/RESUME.md`** — rewrite it:
   - _Last updated_: today's date.
   - **Current goal**: one line, with the plan id if there is one.
   - **Where it stopped**: what was done this session; files touched; the exact state of anything half-finished.
   - **Next steps**: numbered, concrete, first step small enough to start immediately.
   - **Open questions for the user**.
   - **How to verify**: the commands that prove the current state works, and their last real result (pass/fail). Never write "passing" for something you did not run.
2. **`.x/.status/status.md`** — update the row for the active plan (State: planned / in-progress / blocked / review / done).
3. **`.x/.task/tasks.md`** — move finished items to Done, add new ones.
4. **`.x/.memory/facts.md`** — add any convention, gotcha or decision learned this session (one bullet each, newest first). Skip if nothing new.
5. **`.x/.ai-suggest-me/`** — for improvements noticed but not done, add one file each: `YYYY-MM-DD-short-title.md` with what, why, and rough effort.
6. If a significant technical decision was made, also add `docs/decisions/NNNN-title.md`.

Finish with one line: "Checkpoint saved — safe to /clear." and the first next step.
