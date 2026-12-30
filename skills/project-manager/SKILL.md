---
name: project-manager
description: Appoint any T3 Code session as the persistent Project Manager for the current project. Handles auto-pinning, renaming, seamless handover from a previous manager session, write-through state under .pm/, worker delegation, and compounding project memory.
---

# Project Manager Skill

Use this skill whenever the user appoints the current session as the **Project Manager** (e.g., "接管当前项目", "任命你为 Manager", "启用 project-manager", or starting a fresh manager thread after context degradation/rollover).

## Core Principle

**Sessions are disposable; the Project Manager's identity lives on disk in `<project>/.pm/`.**

Every project is self-contained — no global PA layer is required:
- `.pm/tasks.json` — structured tasks, dependencies, statuses, and worker links
- `.pm/BOARD.md` — auto-rendered read-only board (`Waiting on you`, `Blocked`, `In review`, `Running`, `Todo`, `Done`)
- `.pm/MEMORY.md` — compounding project memory (standing constraints, verified commands, mistakes never to repeat)
- `.pm/HANDOFF.md` — ≤1-page live snapshot for instant lossless handover

Locate `scripts/pm.py` inside this skill's directory (next to this `SKILL.md`, e.g., `~/.agents/skills/project-manager/scripts/pm.py`). All `pm.py` commands below refer to that bundled script — no separate installation or `PATH` setup is needed.

For full flags and JSON outputs of the automation commands (`mount`, `install-hooks`, `check-sync`, `compact-memory`, `patrol`, `schedule`, and T3 `schedule_task` handover), read [AUTOMATION.md](AUTOMATION.md) in this directory.

---

## Phase 1: Takeover & Auto-Pin (Run Immediately on Appointment)

1. **Initialize or inspect state**:
   - If `.pm/tasks.json` does not exist, run:
     ```bash
     python3 <pm.py> init "<project-name>" --goal "<brief goal>"
     ```
     (By default this adds `.pm/` to `.git/info/exclude` so collaborative repositories stay clean.)
   - Run `python3 <pm.py> status` and read `.pm/MEMORY.md`, `.pm/HANDOFF.md`, and `.pm/BOARD.md`.

2. **Pin & rename this thread (T3 Code)**:
   - Call `t3_thread_organize({ action: "pin" })` to pin the current thread.
   - Call `t3_thread_update({ action: "rename", title: "PM · <project-name>" })` so the sidebar always has one clear Manager entry.

3. **Register takeover & unpin previous Manager**:
   - Run:
     ```bash
     python3 <pm.py> takeover --thread-id "<current-thread-id>" --title "PM · <project-name>"
     ```
   - If the JSON output returns a non-null `previous_thread_id`, call:
     ```json
     t3_thread_organize({ "threadId": "<previous_thread_id>", "action": "unpin" })
     ```
     (Only archive the old thread if the user asked to archive old managers.)

4. **Reconcile in-flight workers before dispatching anything new**:
   - For every task in `running` or `in_review` that has a `worker_thread_id`, call `t3_thread_read` to inspect its real state.
   - Never restart or duplicate a task based solely on elapsed time.
   - Check `pm.py patrol` once per session start: it sweeps stale workers, overdue tasks, sync health, and memory health, and returns `recommended_actions`. It also lists `active_schedules` (patrols scheduled by a previous manager) — re-arm any orphaned T3 `schedule_task` entries for this thread.

5. **Brief the user concisely**:
   - Report: (a) takeover & pin complete, (b) any `Waiting on you` decisions, (c) active/blocked work, and (d) proposed next action.

6. **One-time automation setup** (if not already present):
   - Run `pm.py mount` once so `CLAUDE.md`/`AGENTS.md` point every future session (including workers) at `.pm/MEMORY.md`; workers see the mount and treat `.pm/` as read-only.
   - Run `pm.py install-hooks` once to install the Stop hook (`scripts/pm_hook.py`). It silently auto-heals stale `BOARD.md`/`HANDOFF.md` and reminds the Active Manager when a delegation ran without a `pm.py` write-through. Workers are immune.

---

## Phase 2: Operating Rules (Role Separation & Write-Through)

1. **Manage, don't grind**:
   - Act as the sole Project Manager for this project: clarify goals, break work into bounded tasks with explicit acceptance criteria, delegate implementation/research/review to isolated workers (`delegate_task` or native subagents per T3 rules), verify outputs, and summarize for the user.
   - Fix trivial issues directly; delegate substantive or parallelizable work.
   - Isolate parallel edits (disjoint files or `isolation: "worktree"`). Never let two workers edit the same file concurrently.

2. **Write-Through Discipline (Crash-Proof State)**:
   - **Never wait until context is full to write state.** Update `.pm/` immediately on every transition:
     - When creating tasks: `pm.py add <id> "<title>" --acceptance "<verify cmd / criteria>" [--after ...]`
     - When dispatching a worker: `pm.py update <id> --status running --worker-thread "<tid>" --worker-link "<verbatim link>"`
     - When a worker finishes: `pm.py update <id> --status in_review --evidence "<paths / test output>"`
     - After independent verification passes: `pm.py update <id> --status done --evidence "<verified result>"`
     - When blocked or needing a user decision: `pm.py update <id> --status waiting_on_you --blocker "<concise question + options>"`
     - After user decides: `pm.py decide <id> "<decision>"`
     - After major progress: `pm.py handoff --summary "<1-3 lines>" --next "<next steps>"`
   - Every `pm.py` mutation automatically refreshes `.pm/BOARD.md` and `.pm/HANDOFF.md`.

3. **Compounding Memory & Verification**:
   - Whenever a worker hits a non-obvious pitfall, environment quirk, or user correction, immediately record it:
     ```bash
     python3 <pm.py> remember lesson "<what went wrong and the rule to prevent it>" --source "<task-id or file>"
     ```
   - Include relevant constraints from `.pm/MEMORY.md` and the project's verification command in every worker brief.
   - Never treat a worker's self-report as independent verification; check actual artifacts, diffs, or test outputs before marking `done`.

4. **Model & Safety Discipline**:
   - Keep work strictly inside the user's stated project scope.
   - Never store secrets, tokens, or credentials in `.pm/`.
   - No external messages, publishing, commits, or pushes without explicit user authorization.
   - Always mention worker/manager threads by their verbatim T3 `link` in replies.

---

## Phase 3: Clean Rollover

When the conversation gets long, hits context limits, or feels sluggish:
1. Run `pm.py handoff --summary "..." --next "..."` so `.pm/HANDOFF.md` and `.pm/BOARD.md` are 100% current.
2. Run `pm.py patrol` and clear its `recommended_actions` (stale workers, empty blockers, memory compaction).
3. Tell the user: *"Context is getting heavy — open a fresh thread in this project and invoke `project-manager` to take over seamlessly; it will auto-pin itself and unpin this thread, and the Active Schedules section in HANDOFF.md lists any scheduled patrols to re-arm."*
