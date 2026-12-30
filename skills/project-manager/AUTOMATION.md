# PM Automation Reference

Full CLI reference for the `project-manager` automation commands. All commands
run as `python3 <pm.py> --root <project-root> <command> ...` and are pure
standard-library Python 3.11+. The core lifecycle commands (`init`, `takeover`,
`status`, `add`, `update`, `decide`, `remember`, `handoff`, `show`, `render`)
are documented in [SKILL.md](SKILL.md); this file covers `mount`,
`install-hooks`, `check-sync`, `compact-memory`, `schedule`, `patrol`, and the
Stop hook.

---

## `pm.py mount` — CLAUDE.md / AGENTS.md Auto-Mount

Idempotently inserts a bounded marker block into the agent instruction files so
every future session reads `.pm/MEMORY.md` at startup and treats `.pm/` as
read-only unless it is the Active Manager:

```markdown
<!-- PM_MEMORY_MOUNT_START -->
## Project Memory (`.pm/`)

- Read `.pm/MEMORY.md` at session start for verified project rules, commands, and pitfalls.
- Treat `.pm/` as read-only in ordinary/worker threads; only the active Project Manager (`project-manager` skill) mutates `.pm/` via `pm.py`.
<!-- PM_MEMORY_MOUNT_END -->
```

```bash
pm.py mount [--target <file>]... [--create] [--unmount]
```

- **Target discovery** (no `--target`): mounts the first existing files among
  `.agent/CLAUDE.md`, `.agent/AGENTS.md`, `CLAUDE.md`, `AGENTS.md`, `GEMINI.md`,
  `.claude/CLAUDE.md`, `.codex/AGENTS.md`, deduplicated by resolved path
  (symlinked duplicates such as `.claude/CLAUDE.md -> ../.agent/CLAUDE.md` are
  edited once, via the canonical file, without replacing the symlink).
- If none exist (or `--create`): creates/mounts `.agent/CLAUDE.md` +
  `.agent/AGENTS.md` when `.agent/` exists, otherwise root `CLAUDE.md` +
  `AGENTS.md`.
- **Relative memory path**: files at project root or inside `.agent/`,
  `.agents/`, `.claude/`, `.codex/` reference `.pm`; files in a subdirectory
  (e.g. `hza/CLAUDE.md`) reference `../.pm` (POSIX-relative).
- `--unmount` removes the marker block cleanly, preserving surrounding content.
- Output: `{"mounted": [...], "unmounted": [...]}`.
- `pm.py init ... --mount` mounts during initialization and adds `"mounted": [...]`
  to the init JSON; bare `init` stays unchanged.

---

## `pm.py install-hooks` — Stop Hook Installation

```bash
pm.py install-hooks [--user | --project] [--uninstall]
pm.py uninstall-hooks [--user | --project]
```

- `--project` (default): merges the `Stop` hook into `<root>/.claude/settings.local.json`
  (Claude Code `hooks.Stop` array) and `<root>/.agents/hooks.json` (or `.agent/hooks.json`
  when `.agent/` exists and `.agents/` does not; top-level `"pm-state-sync": {"Stop": [...]}`).
- `--user`: merges into `~/.claude/settings.json` and `~/.gemini/config/hooks.json`.
- Preserves all existing settings and other hooks; running twice changes nothing.
- Output: `{"scope": "project"|"user", "updated": [<paths changed>], "hook_script": "<pm_hook.py path>"}`.

---

## `scripts/pm_hook.py` — Stop Hook Behavior

Fast, zero-dependency Stop hook. Reads the harness JSON payload from stdin,
auto-detects Claude Code (`settings.json`) vs Antigravity (`hooks.json`), and
**fails open** (allows) on any error.

1. **Loop guards**: Claude `stop_hook_active`, or Antigravity
   `continuationActive` / `terminationReason != "NO_TOOL_CALL"` → allow.
2. **Locates** `<root>/.pm/tasks.json` by walking up from `cwd`; absent → allow.
3. **Manager identity** must match the current `thread_id` or `active_session_id`. Workers, retired sessions and unknown callers exit without writes. Transcript text cannot establish identity.
4. **Silent auto-heal** restores stale or missing board and handoff files only for the active manager.
5. **Write-through check**: in the current turn (after the last *real* user
   prompt — tool results also appear as `type: "user"` but carry
   `tool_result` blocks and are skipped), if an orchestration event ran
   (`delegate_task`, `invoke_subagent`, `t3_thread_launch`, `task_cancel`,
   `spawn_agent`, `Delegated task …`) with **no** `pm.py` mutating command at
   or after it, or a structural warning exists (`running_missing_worker`,
   `waiting_missing_blocker`), the hook reminds:
   - Claude Code: `{"decision": "block", "reason": "..."}` (exit 0).
   - Antigravity: `{"decision": "continue", "reason": "..."}` (exit 0); allow
     prints `{"decision": "allow"}`.

Takeover assigns `active_session_id` from `--session-id`, `CLAUDE_SESSION_ID` or `ANTIGRAVITY_CONVERSATION_ID`. A new thread clears any omitted link and unprovided session identity. The last ten `session_ids` are history only. Re-register legacy managers with takeover to bind a harness ID.

---

## `pm.py check-sync` — State Consistency

```bash
pm.py check-sync [--fix]
```

Checks:
- `board_stale` / `handoff_stale`: file missing, or its mtime + 0.05 s is older
  than `tasks.json` (rendering happens right after writes, so equal mtimes pass).
- `running_missing_worker:<id>`: `running` task with neither `worker_thread_id`
  nor `worker_link`.
- `waiting_missing_blocker:<id>`: `waiting_on_you`/`blocked` task with empty `blocker`.

`--fix` re-renders stale `BOARD.md`/`HANDOFF.md`. Output:
`{"ok": bool, "fixed": [...], "warnings": [...]}`.

---

## `pm.py compact-memory` — MEMORY.md Deduplication

```bash
pm.py compact-memory [--dry-run] [--keep-decisions-per-task 1]
```

- Preserves everything outside `## Decisions & Lessons` verbatim (including any
  later `## ` sections).
- Parses `- [<ts>] **<category>** (\`<tag>\`): <body>` bullets; unstructured
  lines are preserved in an other/notes bucket (nothing is dropped).
- Deduplicates identical `(category, body-without-source-tag)` entries (decisions also require the same task ID) — the
  latest timestamp wins, unique `_(source: ...)_` tags are merged.
- Supersedes older `**decision** (`<task-id>`)` entries beyond
  `--keep-decisions-per-task` (default 1), keeping the newest.
- Output order: `rule`, `verify`, `path`, `decision`, `lesson`, remaining
  categories in first-seen order, then unstructured lines.
- On a changed, non-dry run, archives the previous file to
  `.pm/archive/MEMORY-<YYYYMMDD-HHMMSS>.md` first.
- Output: `{"changed", "before_entries", "after_entries", "deduplicated",
  "superseded", "line_count", "archived_to"}`.

---

## `pm.py schedule` — Scheduled Patrol Metadata

Records active T3 `schedule_task` metadata in `state["schedules"]` so a
manager handover never orphans a scheduled patrol:

```bash
pm.py schedule add <id> "<title>" [--spec "..."] [--thread-id "..."]
pm.py schedule remove <id>
pm.py schedule list   # JSON array
```

When non-empty, schedules render as an `## Active Schedules` section in
`HANDOFF.md`, a compact `- **Active Schedules**: ...` bullet in `BOARD.md`, and
an `"active_schedules"` key in `takeover` and `status` JSON.

Read `active_schedules` from takeover or status and `schedules` from patrol. For each old patrol, update it in place with `schedule_task({ scheduledTaskId: oldId, ... })`. If migration requires replacement, first disable it with `schedule_task({ scheduledTaskId: oldId, enabled: false })` and confirm it is disabled. Only then create one replacement. After remote confirmation, refresh local metadata with `pm.py schedule remove <old-id>` and `pm.py schedule add <confirmed-id> "<title>" --spec "<spec>" --thread-id <new-thread-id>`. If migration fails, retain the old record and report the failure.

---

## Worker Lifecycle

- At takeover and every patrol, reconcile `active_workers`, `unsettled_workers` (including prior attempts), and orphaned runs from the previous manager’s activity. Read each thread with `t3_thread_read` first. Recover missing IDs from dispatch records. Never cancel or restart solely because of age.
- Record the delegate’s task ID, thread ID and verbatim link together. Reassignment saves the previous worker in `worker_attempts`. Use `pm.py show <id>` for audit.
- On completion, record evidence in review, independently check the artifacts and acceptance criteria, then run `pm.py update <id> --status done --worker-status completed --evidence "<verified result>"`.
- Before replacing a running delegate, call `task_cancel({ taskId: delegate_task_id })` and confirm it stopped. Record cancellation and the reason before dispatching a replacement. On failure, record the evidence and reason with `--status blocked --worker-status failed --blocker "<reason>" --evidence "<details>"`.
- After verification or confirmed failure/cancellation, settle the unused worker with `t3_thread_organize({ threadId: worker_thread_id, action: "settle" })`. Once confirmed, run `pm.py update <id> --settled` before reassigning. For historical attempts, use `pm.py update <id> --prior-attempt <prior_attempt from patrol> --settled`. Never stamp a different current worker.
- The board lists the ten most recently updated done tasks. After reconciliation, preview `pm.py archive-tasks --before 30d --dry-run` before removing the dry-run flag. Archived IDs remain valid dependencies.

Use `pm.py update <id> --worker-thread <tid> --worker-link "<link>" --delegate-task-id <taskId> --worker-kind delegate --worker-status running` at dispatch. Use `--settled-at <ISO timestamp>` for a known settlement time. Archive cutoffs accept ISO dates, integer days or days with a `d` suffix. Naive dates use UTC+08:00. Archives under `.pm/archive/tasks-<stamp>.json` contain full records. `archived_done_ids` reserves their IDs and keeps completed dependencies resolvable.

## `pm.py patrol` — Session Health Sweep

```bash
pm.py patrol [--stale-minutes 120] [--memory-max-lines 120] [--refresh]
```

Returns JSON with:
- `active_workers`: `running`/`in_review` tasks with `age_minutes` (since
  `updated_at`) and `is_stale`.
- `unsettled_workers` includes current and prior assignments lacking settlement.
- `overdue_tasks`: tasks past their `due` timestamp and not `done`.
- `waiting_on_you`, `blocked`: id/title/blocker lists.
- `sync_check`: `check-sync` result; `--refresh` auto-fixes stale board/handoff.
- `memory_health`: `line_count`, `entry_count`, `duplicate_count`,
  `needs_compaction` (over `--memory-max-lines` or has duplicates).
- `schedules`: active schedule list.
- `recommended_actions`: prioritized, actionable follow-ups (empty ⇒
  "No action needed — project state is healthy.").

Run once at session start and before rollover; work through
`recommended_actions` top-down.
