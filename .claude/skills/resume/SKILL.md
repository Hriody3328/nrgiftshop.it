---
name: resume
description: Pick up work where the last session stopped, from the project's .x/ workspace. Use when the user types /resume, or says "continue", "where were we", "resume the last task" in a project that has a .x/ folder.
---
# Resume from the workspace

1. Read `.x/RESUME.md`, `.x/.status/status.md` and `.x/.task/tasks.md`. If `.x/` does not exist, say so and offer `/x-init`.
2. If RESUME.md names an active plan, read `docs/plan-<id>/plan.md` (only the parts needed for the next step).
3. Skim `.x/.memory/facts.md` for rules that apply to the next step.
4. Check reality against the notes: run `git status` and `git log --oneline -5`. If the code has moved on from what RESUME.md says, trust the code and point out the difference.
5. Reply briefly:
   - the goal, in one line
   - what is done and what is next (the first 1–3 steps)
   - open questions from RESUME.md that still need the user
   - anything in `.x/.ai-suggest-me/` waiting for a decision (titles only)
6. Then continue with the next step unless it needs the user's answer first.
