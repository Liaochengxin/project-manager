---
name: project-manager
description: Appoint any T3 Code session as the persistent Project Manager for the current project. Handles auto-pinning, renaming, seamless handover from a previous manager session, write-through state under .pm/, automatic delegation of implementation, task-level discussions, and compounding project memory.
---

# Project Manager Skill

Use this skill whenever the user appoints the current session as the **Project Manager** (e.g., "接管当前项目", "任命你为 Manager", "启用 project-manager", or starting a fresh manager thread after context degradation/rollover).

## Core Principle

**Sessions are disposable; the Project Manager's identity lives on disk in `<project>/.pm/`.**

Every project is self-contained — no global PA layer is required:
- `.pm/tasks.json` — structured tasks, dependencies, statuses, and worker links
- `.pm/BOARD.md` — auto-rendered read-only board (`Waiting on you`, `Blocked`, `In review`, `Running`, `Todo`, `Done`)
- `.pm/tasks/` — generated task pages with steps, outputs, decisions and worker references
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

3. **Register takeover and unpin the previous manager**
   - Read `threadId` from the rename result. Call `t3_thread_read({ threadId })` and copy its verbatim `link`.
   - Run `python3 <pm.py> takeover --thread-id "<threadId>" --link "<verbatim link>" --title "PM · <project-name>"`. Supply `--session-id` if the harness ID is available outside the environment.
   - For a non-null `previous_thread_id`, call `t3_thread_organize({ threadId: previous_thread_id, action: "unpin" })`. Settle the previous manager only on user request.

4. **Reconcile before dispatch**
   - Run `pm.py patrol`, follow Worker Lifecycle below, and review `recommended_actions`.
   - Read `active_schedules` from takeover or status and `schedules` from patrol. For each old patrol, update it in place with `schedule_task({ scheduledTaskId: oldId, ... })`. If migration requires replacement, first disable it with `schedule_task({ scheduledTaskId: oldId, enabled: false })` and confirm it is disabled. Only then create one replacement. After remote confirmation, refresh local metadata with `pm.py schedule remove <old-id>` and `pm.py schedule add <confirmed-id> "<title>" --spec "<spec>" --thread-id <new-thread-id>`. If migration fails, retain the old record and report the failure.

5. **Brief the user concisely**:
   - Report: (a) takeover & pin complete, (b) any `Waiting on you` decisions, (c) active/blocked work, and (d) proposed next action.

6. **Automation setup** (on first use and after upgrading):
   - Run `pm.py mount` to refresh role instructions so `CLAUDE.md`/`AGENTS.md` point every future session (including workers) at `.pm/MEMORY.md`; workers see the mount and treat `.pm/` as read-only.
   - Run `pm.py install-hooks` once to install the Stop hook (`scripts/pm_hook.py`). It silently auto-heals stale `BOARD.md`/`HANDOFF.md` and reminds the Active Manager when a delegation ran without a `pm.py` write-through. Workers are immune.

---

## Phase 2: Operating Rules (Role Separation & Write-Through)

1. **Delegate implementation by default**:
   - This rule applies only to the appointed PM. Answer discussion, planning and status requests directly. Inspect the project and run independent verification as needed. Maintain PM state and its mounts/hooks yourself.
   - For every implementation request, dispatch a worker without waiting for the user to say “delegate”. This includes small fixes, documentation, test writing and revisions. Implement directly only when the user explicitly requests it for this task and the runtime permits it. If delegation is unavailable, record the blocker, explain what failed and continue independent PM work. Never silently switch to implementing.
   - Use one worker for a small change. Split larger goals into independently verifiable deliverables, one task per assignment. Record dependencies with `--after` and dispatch only ready tasks. Serialize overlapping writes or isolate parallel work in disjoint files or separate worktrees. Delegate bounded research and review when needed.
   - Give each worker its task ID, objective, permitted files, constraints, acceptance criteria and verification command. Require a concise report of progress, decisions from direct replies, remaining blockers and evidence. Workers never edit `.pm/` or assume the PM role.

2. **Write-Through Discipline (Crash-Proof State)**:
   - **Never wait until context is full to write state.** Update `.pm/` immediately on every transition:
     - When creating tasks: `pm.py add <id> "<title>" --acceptance "<verify cmd / criteria>" [--after ...]`
     - When dispatching a T3 delegate (native workers below): `pm.py update <id> --status running --worker-thread "<tid>" --worker-link "<verbatim link>" --delegate-task-id "<taskId>" --worker-kind delegate --worker-status running`
     - When a worker finishes: `pm.py update <id> --status in_review --evidence "<paths / test output>"`
     - After independent verification passes: `pm.py update <id> --status done --evidence "<verified result>"`
     - On progress: `pm.py update <id> --step "<step>" --output "<artifact>"` and later `pm.py update <id> --complete-step 1`. Each flag is repeatable. Track meaningful milestones only.
     - When work cannot proceed without an external dependency: `pm.py update <id> --status blocked --blocker "<cause and next action>"`
     - When the user must decide: `pm.py update <id> --status waiting_on_you --blocker "<concise question + options>"`
     - After a confirmed decision: `pm.py decide <id> "<decision>" --next-status <actual-status>`
     - After major progress: `pm.py handoff --summary "<1-3 lines>" --next "<next steps>"`
   - Task changes automatically refresh the board, task pages and handoff.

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

## Worker conversations and decisions

- Follow the host's delegation rules. For a T3 delegate, record the returned IDs and verbatim link. For native workers, check `t3_thread_list({ includeSubagents: true })` for a title matching the native handle. Confirm the parent with `t3_thread_read` (`parentThreadId` must match this PM). Only use a unique verified match. Record `--worker-kind native --worker-thread "<threadId>" --worker-link "<verbatim link>" --worker-status running --status running` and preserve the native handle in a note for follow-up. If no match is verifiable, use the actual native worker ID as `--worker-thread`, omit the link and use native follow-up tools. Never invent a T3 URL or delegate task ID.
- Keep task-specific discussion with the current worker where supported. A Markdown link opens a session in compatible viewers. It cannot guarantee reply support or notify the PM. Keep workers awaiting a response open. If direct replies are unavailable, relay the answer through the PM.
- On worker reports, takeover and patrol, check `waiting_on_you` alongside active and unsettled assignments. Use `pm.py show <id>` to identify the current assignment. Read its T3 thread with `t3_thread_read` or use the native report. Confirm the user's answer and its scope before recording it once. Leave unanswered questions pending. Send the decision to the worker if needed. Use `--next-status running` only after work resumes, `todo` if awaiting dispatch or `in_review` for delivered work. A decision record alone cannot resume a worker.
- Escalate unresolved questions with options and a recommendation, cross-task impacts, scope changes and verified outcomes. Keep routine execution details on the task page. Preserve material decisions without copying transcripts.

## Worker Lifecycle

- At takeover and every patrol, reconcile active workers, pending decisions, unsettled attempts and orphaned runs from the prior manager. Read each T3 thread first and recover missing IDs from dispatch records. Never cancel or restart solely because of age.
- Record the delegate’s task ID, thread ID and verbatim link together. Reassignment saves the previous worker in `worker_attempts`. Use `pm.py show <id>` for audit.
- On completion, record evidence in review, independently check the artifacts and acceptance criteria, then run `pm.py update <id> --status done --worker-status completed --evidence "<verified result>"`.
- Before replacing a running delegate, call `task_cancel({ taskId: delegate_task_id })` and confirm it stopped. Record cancellation and the reason before dispatching a replacement. On failure, record the evidence and reason with `--status blocked --worker-status failed --blocker "<reason>" --evidence "<details>"`.
- After verification or confirmed failure/cancellation, settle each unused T3 thread (including verified native threads) with `t3_thread_organize({ threadId: worker_thread_id, action: "settle" })`. Once confirmed, run `pm.py update <id> --settled` before reassigning. For historical attempts, use `pm.py update <id> --prior-attempt <prior_attempt from patrol> --settled`. Never stamp a different current worker.
- For native workers use native tools to follow up, stop or release them. Only record settlement after confirmed cleanup. Never pass a native ID to a T3 thread or delegate operation.
- The board lists the ten most recently updated done tasks. After reconciliation, preview `pm.py archive-tasks --before 30d --dry-run` before removing the dry-run flag. Archived IDs remain valid dependencies.

## Phase 3: Clean Rollover

When the conversation gets long, hits context limits, or feels sluggish:
1. Run `pm.py handoff --summary "..." --next "..."` so `.pm/HANDOFF.md` and `.pm/BOARD.md` are 100% current.
2. Run `pm.py patrol` and clear its `recommended_actions` (stale workers, empty blockers, memory compaction).
3. Tell the user: *"Context is getting heavy — open a fresh thread in this project and invoke `project-manager` to take over seamlessly; it will auto-pin itself and unpin this thread, and the Active Schedules section in HANDOFF.md lists any scheduled patrols to migrate."*
