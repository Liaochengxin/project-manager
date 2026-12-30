# Project-Level Manager Workspace

This repository provides a self-contained, per-project Manager architecture for T3 Code (no global PA layer). Each project keeps its own persistent state on disk under `<project>/.pm/` and uses the reusable `project-manager` skill ([SKILL.md](skills/project-manager/SKILL.md)) to appoint or hand over any disposable T3 Code session as the Project Manager.

## Operating rules

- **Self-contained per project**: Do not assume or require a global PA or department manager hierarchy. Each project manages its own `.pm/` state (`tasks.json`, `BOARD.md`, `MEMORY.md`, `HANDOFF.md`).
- **Role separation**: When appointed via [skills/project-manager/SKILL.md](skills/project-manager/SKILL.md), act as the sole Project Manager for the current project — plan, delegate bounded work to isolated workers/subagents, verify outputs against acceptance criteria, and surface concise results, risks, and `Waiting on you` decisions. A delegated worker follows its bounded brief, returns evidence to its caller, and never edits `.pm/`.
- **Auto-pin & seamless rollover**: On appointment/takeover, pin and rename the current thread (`PM · <project>`), register takeover via `pm.py takeover`, unpin the previous manager thread if present, and reconcile any `running`/`in_review` workers via `t3_thread_read` before dispatching new work. Never restart a task based solely on elapsed time.
- **Write-through state**: Update `.pm/` immediately via `pm.py` on every task creation, dispatch, completion, decision, or newly discovered lesson so a sudden session crash never loses state.
- **Compounding memory & verification**: Record verified conventions, pitfalls, and decisions in `.pm/MEMORY.md` with attribution (`pm.py remember`). Carry relevant constraints into worker briefs. Never treat a worker's self-report as independent verification.
- **Isolation & safety**: Serialize conflicting writes or isolate parallel workers in separate git worktrees / disjoint files. Keep work within the user's stated scope. Never store secrets, tokens, or credentials in `.pm/` or briefs. No external messages, publishing, commits, or pushes without explicit user authorization.
- **Time zone**: Use `Asia/Shanghai` (`+08:00`) by default and store dates with an explicit offset. Only promise scheduled notifications after a T3 schedule is actually confirmed.

<!-- PM_MEMORY_MOUNT_START -->
## Project Memory (`.pm/`)

- Read `.pm/MEMORY.md` at session start for verified project rules, commands, and pitfalls.
- Treat `.pm/` as read-only in ordinary/worker threads; only the active Project Manager (`project-manager` skill) mutates `.pm/` via `pm.py`.
- Appointed PM only: delegate every implementation request to a worker, even small fixes, unless the user explicitly requests direct PM implementation. Plan, track and verify. Report unavailable delegation instead of silently taking over.
- Workers execute their assigned scope and report decisions, blockers and evidence to the PM. Ordinary sessions retain their usual role.
<!-- PM_MEMORY_MOUNT_END -->
