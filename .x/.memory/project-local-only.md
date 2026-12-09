---
name: project-local-only
description: nr-gift-shop — every file Claude creates (memory, scratch, artifacts, notes) lives inside the project folder; nothing global, nothing published
metadata:
  type: feedback
---

User rule (2026-12-09): all work for this project stays inside the project folder so another PC can resume from git with no gaps.
- Memory → `.x/.memory/` (never the global ~/.claude/projects/... memory folder).
- Scratch / temp output → `.x/.tmp/` (git-ignored), never the system scratchpad or /tmp.
- Pages, HTML, diagrams → local files in `.x/.artifacts/` or `docs/`; never publish claude.ai artifacts or Claude Docs.
- Skills and agents used here are copied into `.claude/skills` and `.claude/agents`.

**Why:** resume on any PC from the repo alone, without relying on one machine's global setup, and avoid confusion/hallucination from missing context.
**How to apply:** before writing any file, check the path is under the project root. Related: [[docs-first-no-build]]
