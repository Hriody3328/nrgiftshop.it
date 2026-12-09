---
name: plan-new
description: Create a new numbered feature/ticket plan in docs/plan-<id>/ from a requirement, using the architect agent, and register it in the .x/ workspace. Use when the user types /plan-new <id> <title>, or asks to plan a new feature or ticket.
---
# Create a plan

Arguments: $ARGUMENTS — expected `<id> <title>`, e.g. `118 Occupation loading report`. If the id is missing, use the next free number after the highest existing `docs/plan-*`.

1. If `docs/plan-<id>/` already exists, stop and ask whether to revise it instead.
2. Gather the requirement: the user's description, any matching file in `docs/BRD/`, and related earlier plans or `docs/decisions/`. If acceptance criteria are unclear, ask the user now.
3. Run 1–2 `scout` agents on the affected areas, then give `architect` the requirement, acceptance criteria and scout findings.
4. Write `docs/plan-<id>/plan.md`:
   ```markdown
   # Plan <id> — <title>
   Status: planned · Created: <date> · Requirement: <link to BRD file or one-line summary>

   ## Goal and acceptance criteria
   ## Approach (and rejected alternative)
   ## Work packages (non-overlapping files)
   ## Data / migrations
   ## API contract (endpoints, request/response) — if any
   ## UI (pages, states) — if any
   ## Risks
   ## Verification (exact commands, UI checks)
   ```
5. Add a row to `.x/.status/status.md` (State: planned) and the work packages to `.x/.task/tasks.md` under Next.
6. Show the user a short summary of the plan and ask for approval before building. After approval, build with `/orchestrate plan-<id>`.
