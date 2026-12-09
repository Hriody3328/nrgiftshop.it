---
name: orchestrate
description: Run the full multi-agent team pipeline (scout → architect → implementer → test-engineer → ui-verifier → reviewer + security-auditor → fix → checkpoint) for a feature, refactor or non-trivial bug. Use when the user types /orchestrate, passes a plan id (e.g. /orchestrate plan-118), or asks for a feature to be built end to end.
---
# Orchestrate a task with the agent team

The task is: $ARGUMENTS

Keep the main conversation lean: agents do the reading and building, you coordinate and verify.

## 1. Understand
- If the argument is a plan id and `docs/plan-<id>/plan.md` exists, that plan is the spec — skip to step 4.
- Otherwise restate the goal and acceptance criteria in 2–4 bullets. If a decision only the user can make is missing, ask now.
- If `.x/` exists, read `.x/RESUME.md` and `.x/.memory/facts.md` for context.

## 2. Explore (parallel)
Launch 1–3 `scout` agents in one message, each on a different area (backend models/data, API endpoints, frontend pages/components, tests). Ask for `path:line` locations and conventions to follow.

## 3. Plan
Give `architect` the goal, acceptance criteria and scout findings. For work that will span sessions, save the result as `docs/plan-<id>/plan.md` (use `/plan-new` conventions).
Show the user a short version. For large or risky changes (schema changes, deletions, auth), wait for approval.

## 4. Build
One `implementer` per work package. Parallel only when files do not overlap; backend before frontend when the frontend depends on a new API contract. Give each: its plan section, the files it owns, the stack skill to load, and the checks to run.

## 5. Test
Give `test-engineer` the plan's verification section and the changed files.

## 6. Verify UI (only if the frontend changed)
Give `ui-verifier` the base URL, the pages/flow and the expected results from the plan. If the dev server is not running, ask the user to start it or start it yourself in the background.

## 7. Review (parallel)
Launch `reviewer` and `security-auditor` together on the diff.
Verify each finding yourself before acting on it. Send confirmed findings back to an `implementer`, then re-run steps 5–6. Stop after two fix rounds and report what remains.

## 8. Checkpoint and report
- If `.x/` exists, run the `checkpoint` steps (RESUME, status, tasks, facts; suggestions into `.ai-suggest-me/`).
- Report: what changed (files, one line each); how it was verified (commands and their real results, UI checks with screenshots); open issues and skipped checks.
Do not claim anything passed that you did not see pass.
