# Personal Agent — Per-Project Manager Architecture

A lightweight, **per-project Manager** workflow for T3 Code (works across local Mac, Mac mini, and remote clusters like IHEP, with any model provider).

Instead of maintaining a central global PA or relying on a single long-lived chat session that eventually degrades under context compaction, **every project is self-contained**:

- **Sessions are disposable; the Manager's identity lives on disk (`<project>/.pm/`).**
- **Appoint any fresh thread as Project Manager** via the reusable [`project-manager` skill](skills/project-manager/SKILL.md) — it automatically pins itself, renames itself to `PM · <project>`, unpins the previous manager thread, and resumes from disk with zero context loss.
- **Delegate by default.** Give the appointed PM an implementation goal. It assigns even small fixes to workers, coordinates dependencies and verifies the result. You can still discuss ideas with the PM or explicitly request direct implementation.
- **Reply from the board.** Open `.pm/BOARD.md` to see pending decisions first. Follow the worker link in a compatible T3 viewer to discuss a task where replies are supported. The PM reconciles confirmed decisions from reports or thread reads. If a worker has no accessible conversation, reply through the PM.

---

## Architecture

```text
Any Project Directory (e.g., HZA / HGTD / Sensor DB)
├── .pm/                      # Persistent state (auto-added to .git/info/exclude)
│   ├── tasks.json            # Structured tasks, dependencies, statuses, worker links
│   ├── BOARD.md              # Auto-rendered read-only Kanban board (0 tokens to view)
│   ├── tasks/                # Generated task pages with steps, outputs and decisions
│   ├── MEMORY.md             # Compounding project memory & lessons learned
│   └── HANDOFF.md            # <= 1-page live snapshot for instant lossless handover
│
└── T3 Code Threads (official T3 Code, any model, any environment)
    ├── 📌 PM · <project>     # Appointed via `project-manager` skill; swap anytime
    └── Workers (Subagents)   # Isolated execution (disjoint files / git worktree)
```

---

## Core Components

| File | Purpose |
|---|---|
| [`skills/project-manager/scripts/pm.py`](skills/project-manager/scripts/pm.py) | Standalone Python 3.11+ CLI (standard library only, bundled inside the skill) managing `.pm/` state and auto-rendering `BOARD.md` & `HANDOFF.md` |
| [`pm.py`](pm.py) | Root thin wrapper delegating to `skills/project-manager/scripts/pm.py` |
| [`skills/project-manager/SKILL.md`](skills/project-manager/SKILL.md) | Self-contained skill for Manager appointment, auto-pin/unpin handover, write-through discipline, and worker orchestration |
| [`AGENTS.md`](AGENTS.md) | Workspace operating rules aligned with the per-project Manager model |
| [`tests/test_pm.py`](tests/test_pm.py) | Unit tests covering initialization, handover, dependencies, decisions, memory, and board rendering |

---

## Quick Start

### 1. Initialize `.pm/` in any project

```bash
python3 /path/to/personal_agent/pm.py --root /path/to/your/project init "MyProject" --goal "Deliver verified analysis"
```

By default, `init` appends `.pm/` to `<project>/.git/info/exclude` so collaborative repositories stay clean.

### 2. Appoint a Manager in T3 Code

Open a fresh thread in your project and invoke the `project-manager` skill (e.g., *"Use the project-manager skill to take over this project"*). The Manager will:

1. Read `.pm/MEMORY.md`, `.pm/HANDOFF.md`, and `.pm/BOARD.md`.
2. Pin and rename itself (`PM · MyProject`) via `t3_thread_organize` / `t3_thread_update`.
3. Register takeover with `pm.py takeover` and automatically `unpin` the previous Manager thread.
4. Check active assignments and pending worker replies before dispatching new tasks.

For existing installations, run `python3 pm.py mount` to refresh the role instructions and `python3 pm.py render` to generate task pages. The [automation reference](skills/project-manager/AUTOMATION.md) covers upgrades and hooks. Delegation depends on host permissions. The PM reports a blocked dispatch if the runtime cannot launch a worker.

### 3. Common `pm.py` Commands

```bash
# Check current state (JSON summary for Manager startup)
python3 pm.py status

# Add tasks with acceptance criteria and dependencies
python3 pm.py add spec "Define metrics" --acceptance "Metrics documented in docs/metrics.md"
python3 pm.py add impl "Implement pipeline" --after spec --acceptance "pytest passes"

# After dispatch, record the actual T3 delegate identifiers and link
python3 pm.py update spec --status running \
  --worker-kind delegate --delegate-task-id "task-123" --worker-status running \
  --worker-thread "thread-123" \
  --worker-link "[Define metrics](t3-thread://v2/env/thread-123)"

# Record milestones and outputs on the generated task page
python3 pm.py update spec --step "Compare metrics" --step "Document selection"
python3 pm.py update spec --complete-step 1 --output "Comparison in docs/metrics.md"

# Flag a decision needed from the user
python3 pm.py update spec --status waiting_on_you \
  --blocker "Choose metric A (faster) vs metric B (more conservative)"

# Record the confirmed decision once work resumes
python3 pm.py decide spec "Use metric B" --next-status running

# Record a reusable lesson / pitfall
python3 pm.py remember lesson "Always run pytest inside the conda env" --source impl

# Refresh handoff snapshot before rolling over to a fresh session
python3 pm.py handoff --summary "Spec accepted; impl worker running." --next "Review impl output and run full verify."
```

---

## Verification

Run the test suite:

```bash
python3 -m unittest discover -s tests -v
```

