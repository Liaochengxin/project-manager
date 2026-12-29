#!/usr/bin/env python3
"""Per-project Manager CLI (zero external dependencies, Python 3.11+).

Stores persistent project state under `<project>/.pm/` so any disposable
T3 Code / LLM session can take over as the Project Manager without losing
memory, tasks, active worker links, or decisions.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any

SHANGHAI_TZ = timezone(timedelta(hours=8))

VALID_STATUSES = (
    "todo",
    "running",
    "waiting_on_you",
    "in_review",
    "blocked",
    "done",
)

STATUS_SECTIONS = (
    ("waiting_on_you", "Waiting on you"),
    ("blocked", "Blocked"),
    ("in_review", "In review"),
    ("running", "Running"),
    ("todo", "Todo"),
    ("done", "Done"),
)


def now_iso() -> str:
    return datetime.now(SHANGHAI_TZ).isoformat(timespec="seconds")


def pm_dir(root: Path) -> Path:
    return root / ".pm"


def tasks_path(root: Path) -> Path:
    return pm_dir(root) / "tasks.json"


def board_path(root: Path) -> Path:
    return pm_dir(root) / "BOARD.md"


def memory_path(root: Path) -> Path:
    return pm_dir(root) / "MEMORY.md"


def handoff_path(root: Path) -> Path:
    return pm_dir(root) / "HANDOFF.md"


def load_state(root: Path) -> dict[str, Any]:
    path = tasks_path(root)
    if not path.exists():
        raise SystemExit(
            f"Error: {path} not found. Run `pm.py init <project-name>` first."
        )
    return json.loads(path.read_text(encoding="utf-8"))


def save_state(root: Path, state: dict[str, Any]) -> None:
    state["updated_at"] = now_iso()
    pm_dir(root).mkdir(parents=True, exist_ok=True)
    tasks_path(root).write_text(
        json.dumps(state, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    render_board(root, state)


def render_board(root: Path, state: dict[str, Any]) -> Path:
    project = state.get("project", {})
    manager = state.get("manager", {})
    tasks = state.get("tasks", [])

    lines: list[str] = [
        f"# {project.get('name', root.name)} — Project Board",
        "",
        f"- **Updated**: {state.get('updated_at', now_iso())}",
    ]
    if project.get("goal"):
        lines.append(f"- **Goal**: {project['goal']}")
    if manager.get("thread_id"):
        mgr_label = manager.get("link") or manager.get("title") or manager["thread_id"]
        lines.append(f"- **Active Manager**: {mgr_label}")
    else:
        lines.append("- **Active Manager**: _(unassigned — invoke `project-manager` skill)_")

    counts = {s: 0 for s in VALID_STATUSES}
    for t in tasks:
        st = t.get("status", "todo")
        if st in counts:
            counts[st] += 1

    lines.extend(
        [
            "",
            "| Waiting on you | Blocked | In review | Running | Todo | Done |",
            "|---:|---:|---:|---:|---:|---:|",
            f"| {counts['waiting_on_you']} | {counts['blocked']} | {counts['in_review']} "
            f"| {counts['running']} | {counts['todo']} | {counts['done']} |",
            "",
        ]
    )

    for status_key, heading in STATUS_SECTIONS:
        group = [t for t in tasks if t.get("status") == status_key]
        lines.append(f"## {heading} ({len(group)})")
        lines.append("")
        if not group:
            lines.append("_None._")
            lines.append("")
            continue
        for t in group:
            meta: list[str] = []
            if t.get("due"):
                meta.append(f"due `{t['due']}`")
            if t.get("depends_on"):
                meta.append("after " + ", ".join(f"`{d}`" for d in t["depends_on"]))
            if t.get("worker_link"):
                meta.append(f"worker: {t['worker_link']}")
            elif t.get("worker_thread_id"):
                meta.append(f"worker: `{t['worker_thread_id']}`")
            suffix = f" — {'; '.join(meta)}" if meta else ""
            lines.append(f"- **`{t['id']}`** {t['title']}{suffix}")
            if t.get("acceptance"):
                lines.append(f"  - Acceptance: {t['acceptance']}")
            if t.get("blocker") and status_key in ("blocked", "waiting_on_you"):
                lines.append(f"  - Blocker / Decision needed: {t['blocker']}")
            if t.get("evidence"):
                lines.append(f"  - Evidence: {t['evidence']}")
            if t.get("notes"):
                last_note = t["notes"][-1]
                lines.append(f"  - Latest note ({last_note['at']}): {last_note['text']}")
        lines.append("")

    out = board_path(root)
    out.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return out


def render_handoff(
    root: Path,
    state: dict[str, Any],
    summary: str | None = None,
    next_steps: str | None = None,
) -> Path:
    project = state.get("project", {})
    manager = state.get("manager", {})
    tasks = state.get("tasks", [])

    if summary is not None:
        state.setdefault("handoff", {})["summary"] = summary
    if next_steps is not None:
        state.setdefault("handoff", {})["next_steps"] = next_steps

    ho = state.get("handoff", {})
    waiting = [t for t in tasks if t.get("status") == "waiting_on_you"]
    running = [t for t in tasks if t.get("status") == "running"]
    blocked = [t for t in tasks if t.get("status") == "blocked"]
    in_review = [t for t in tasks if t.get("status") == "in_review"]

    lines: list[str] = [
        f"# Handoff Snapshot — {project.get('name', root.name)}",
        "",
        f"- **Updated**: {state.get('updated_at', now_iso())}",
        f"- **Active Manager Thread ID**: `{manager.get('thread_id') or 'none'}`",
    ]
    if manager.get("link"):
        lines.append(f"- **Active Manager Link**: {manager['link']}")
    if manager.get("previous_thread_id"):
        lines.append(
            f"- **Previous Manager Thread ID**: `{manager['previous_thread_id']}`"
        )

    lines.extend(["", "## Current Situation", "", ho.get("summary") or "_No summary recorded yet._", ""])

    lines.append("## Waiting on You")
    lines.append("")
    if waiting:
        for t in waiting:
            detail = f" — {t['blocker']}" if t.get("blocker") else ""
            lines.append(f"- `{t['id']}` {t['title']}{detail}")
    else:
        lines.append("_None._")
    lines.append("")

    lines.append("## Active Workers (Check via `t3_thread_read` Before Dispatching)")
    lines.append("")
    if running or in_review:
        for t in running + in_review:
            ref = t.get("worker_link") or t.get("worker_thread_id") or "(no worker link recorded)"
            lines.append(f"- `{t['id']}` [{t['status']}] {t['title']} — {ref}")
    else:
        lines.append("_None._")
    lines.append("")

    if blocked:
        lines.append("## Blocked")
        lines.append("")
        for t in blocked:
            detail = f" — {t['blocker']}" if t.get("blocker") else ""
            lines.append(f"- `{t['id']}` {t['title']}{detail}")
        lines.append("")

    lines.extend(["## Next Steps", "", ho.get("next_steps") or "_None recorded._", ""])

    out = handoff_path(root)
    out.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return out


def ensure_git_exclude(root: Path) -> bool:
    git_dir = root / ".git"
    if not git_dir.is_dir():
        return False
    exclude = git_dir / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    existing = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
    entries = {line.strip() for line in existing.splitlines()}
    if ".pm/" not in entries:
        prefix = "" if (not existing or existing.endswith("\n")) else "\n"
        exclude.write_text(existing + prefix + ".pm/\n", encoding="utf-8")
        return True
    return False


def find_task(state: dict[str, Any], task_id: str) -> dict[str, Any]:
    for t in state.get("tasks", []):
        if t["id"] == task_id:
            return t
    raise SystemExit(f"Error: task `{task_id}` not found.")


def cmd_init(args: argparse.Namespace) -> None:
    root = Path(args.root).resolve()
    pm_dir(root).mkdir(parents=True, exist_ok=True)
    if tasks_path(root).exists() and not args.force:
        state = load_state(root)
        render_board(root, state)
        if not handoff_path(root).exists():
            render_handoff(root, state)
        print(f"Already initialized at {pm_dir(root)} (refreshed BOARD.md).")
        return

    ts = now_iso()
    state: dict[str, Any] = {
        "schema_version": 1,
        "project": {
            "name": args.name or root.name,
            "root": str(root),
            "goal": args.goal or "",
        },
        "manager": {
            "thread_id": None,
            "link": None,
            "title": None,
            "previous_thread_id": None,
            "updated_at": None,
        },
        "handoff": {
            "summary": "Project initialized. Ready for manager takeover.",
            "next_steps": "Break down initial tasks and confirm verification command.",
        },
        "tasks": [],
        "created_at": ts,
        "updated_at": ts,
    }
    save_state(root, state)
    render_handoff(root, state)

    mem = memory_path(root)
    if not mem.exists() or args.force:
        mem.write_text(
            f"# Project Memory — {state['project']['name']}\n\n"
            "Keep this file concise and high-signal: standing constraints, verified "
            "commands/paths, key decisions, and mistakes never to repeat.\n\n"
            "## Standing Instructions\n\n"
            "- Manager plans, delegates, verifies, and updates `.pm/` on every state change (write-through).\n"
            "- Workers execute bounded tasks in isolation and never edit `.pm/` directly.\n\n"
            "## Decisions & Lessons\n\n",
            encoding="utf-8",
        )

    excluded = ensure_git_exclude(root) if args.exclude_git else False
    print(
        json.dumps(
            {
                "initialized": str(pm_dir(root)),
                "project": state["project"]["name"],
                "git_excluded": excluded,
            },
            ensure_ascii=False,
        )
    )


def cmd_takeover(args: argparse.Namespace) -> None:
    root = Path(args.root).resolve()
    state = load_state(root)
    mgr = state.setdefault("manager", {})
    prev_id = mgr.get("thread_id")
    if prev_id == args.thread_id:
        prev_id = mgr.get("previous_thread_id")

    mgr["previous_thread_id"] = prev_id
    mgr["thread_id"] = args.thread_id
    mgr["link"] = args.link or mgr.get("link")
    mgr["title"] = args.title or f"PM · {state['project']['name']}"
    mgr["updated_at"] = now_iso()

    save_state(root, state)
    render_handoff(root, state)

    print(
        json.dumps(
            {
                "project": state["project"]["name"],
                "active_thread_id": mgr["thread_id"],
                "previous_thread_id": prev_id if prev_id != args.thread_id else None,
                "recommended_title": mgr["title"],
            },
            ensure_ascii=False,
        )
    )


def cmd_status(args: argparse.Namespace) -> None:
    root = Path(args.root).resolve()
    state = load_state(root)
    tasks = state.get("tasks", [])
    by_status = {
        s: [
            {
                "id": t["id"],
                "title": t["title"],
                "worker_link": t.get("worker_link"),
                "worker_thread_id": t.get("worker_thread_id"),
                "blocker": t.get("blocker"),
            }
            for t in tasks
            if t.get("status") == s
        ]
        for s in VALID_STATUSES
    }
    print(
        json.dumps(
            {
                "project": state.get("project"),
                "manager": state.get("manager"),
                "updated_at": state.get("updated_at"),
                "files": {
                    "board": str(board_path(root)),
                    "memory": str(memory_path(root)),
                    "handoff": str(handoff_path(root)),
                },
                "counts": {k: len(v) for k, v in by_status.items()},
                "waiting_on_you": by_status["waiting_on_you"],
                "blocked": by_status["blocked"],
                "in_review": by_status["in_review"],
                "running": by_status["running"],
            },
            indent=2,
            ensure_ascii=False,
        )
    )


def cmd_add(args: argparse.Namespace) -> None:
    root = Path(args.root).resolve()
    state = load_state(root)
    existing_ids = {t["id"] for t in state["tasks"]}
    if args.id in existing_ids:
        raise SystemExit(f"Error: task `{args.id}` already exists.")

    deps = [d.strip() for d in (args.after or "").split(",") if d.strip()]
    for dep in deps:
        if dep not in existing_ids:
            raise SystemExit(f"Error: dependency `{dep}` does not exist.")

    ts = now_iso()
    task = {
        "id": args.id,
        "title": args.title,
        "status": "todo",
        "depends_on": deps,
        "acceptance": args.acceptance or "",
        "due": args.due or "",
        "worker_thread_id": "",
        "worker_link": "",
        "blocker": "",
        "evidence": "",
        "notes": [],
        "created_at": ts,
        "updated_at": ts,
    }
    state["tasks"].append(task)
    save_state(root, state)
    render_handoff(root, state)
    print(f"Added task `{task['id']}`: {task['title']}")


def cmd_update(args: argparse.Namespace) -> None:
    root = Path(args.root).resolve()
    state = load_state(root)
    task = find_task(state, args.id)

    if args.status:
        if args.status not in VALID_STATUSES:
            raise SystemExit(f"Error: invalid status `{args.status}`.")
        if args.status == "running":
            unmet = [
                dep
                for dep in task.get("depends_on", [])
                if find_task(state, dep).get("status") != "done"
            ]
            if unmet and not args.force:
                raise SystemExit(
                    f"Error: cannot start `{task['id']}`; unmet dependencies: {', '.join(unmet)}"
                )
        task["status"] = args.status
        if args.status in ("running", "in_review", "done") and args.blocker is None:
            task["blocker"] = ""

    if args.worker_thread is not None:
        task["worker_thread_id"] = args.worker_thread
    if args.worker_link is not None:
        task["worker_link"] = args.worker_link
    if args.blocker is not None:
        task["blocker"] = args.blocker
    if args.evidence is not None:
        task["evidence"] = args.evidence
    if args.due is not None:
        task["due"] = args.due
    if args.acceptance is not None:
        task["acceptance"] = args.acceptance
    if args.note:
        task.setdefault("notes", []).append({"at": now_iso(), "text": args.note})

    task["updated_at"] = now_iso()
    save_state(root, state)
    render_handoff(root, state)
    print(f"Updated task `{task['id']}` -> {task['status']}")


def cmd_decide(args: argparse.Namespace) -> None:
    root = Path(args.root).resolve()
    state = load_state(root)
    task = find_task(state, args.id)
    ts = now_iso()
    task.setdefault("notes", []).append(
        {"at": ts, "text": f"Decision: {args.decision}"}
    )
    task["blocker"] = ""
    if args.next_status:
        task["status"] = args.next_status
    elif task.get("status") == "waiting_on_you":
        task["status"] = "todo"
    task["updated_at"] = ts
    save_state(root, state)
    render_handoff(root, state)

    mem = memory_path(root)
    if mem.exists():
        with mem.open("a", encoding="utf-8") as f:
            f.write(f"- [{ts}] **decision** (`{task['id']}`): {args.decision}\n")
    print(f"Recorded decision for `{task['id']}` -> {task['status']}")


def cmd_remember(args: argparse.Namespace) -> None:
    root = Path(args.root).resolve()
    _ = load_state(root)
    ts = now_iso()
    src = f" _(source: {args.source})_" if args.source else ""
    line = f"- [{ts}] **{args.category}**: {args.text}{src}\n"
    mem = memory_path(root)
    if not mem.exists():
        mem.write_text("# Project Memory\n\n## Decisions & Lessons\n\n", encoding="utf-8")
    with mem.open("a", encoding="utf-8") as f:
        f.write(line)
    print(f"Appended to {mem}")


def cmd_handoff(args: argparse.Namespace) -> None:
    root = Path(args.root).resolve()
    state = load_state(root)
    save_state(root, state)
    out = render_handoff(root, state, summary=args.summary, next_steps=args.next_steps)
    save_state(root, state)
    print(f"Updated {out}")


def cmd_show(args: argparse.Namespace) -> None:
    root = Path(args.root).resolve()
    state = load_state(root)
    task = find_task(state, args.id)
    print(json.dumps(task, indent=2, ensure_ascii=False))


def cmd_render(args: argparse.Namespace) -> None:
    root = Path(args.root).resolve()
    state = load_state(root)
    b = render_board(root, state)
    h = render_handoff(root, state)
    print(f"Rendered {b} and {h}")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Per-project Manager CLI (.pm/)")
    p.add_argument("--root", default=".", help="Project root directory (default: cwd)")
    sub = p.add_subparsers(dest="command", required=True)

    sp = sub.add_parser("init", help="Initialize .pm/ directory in a project")
    sp.add_argument("name", nargs="?", default="", help="Project display name")
    sp.add_argument("--goal", default="", help="High-level project goal")
    sp.add_argument(
        "--no-exclude-git",
        dest="exclude_git",
        action="store_false",
        default=True,
        help="Do not add .pm/ to .git/info/exclude",
    )
    sp.add_argument("--force", action="store_true", help="Overwrite existing .pm/ files")
    sp.set_defaults(func=cmd_init)

    sp = sub.add_parser("takeover", help="Register current thread as active Manager")
    sp.add_argument("--thread-id", required=True, help="Current T3 thread ID")
    sp.add_argument("--link", default="", help="Verbatim T3 thread markdown link")
    sp.add_argument("--title", default="", help="Manager thread title")
    sp.set_defaults(func=cmd_takeover)

    sp = sub.add_parser("status", help="Print JSON summary for Manager startup")
    sp.set_defaults(func=cmd_status)

    sp = sub.add_parser("add", help="Add a task to the project board")
    sp.add_argument("id", help="Short unique task ID (e.g. bg-fit)")
    sp.add_argument("title", help="Task title")
    sp.add_argument("--acceptance", default="", help="Acceptance criteria / verify command")
    sp.add_argument("--after", default="", help="Comma-separated prerequisite task IDs")
    sp.add_argument("--due", default="", help="Optional due date with timezone offset")
    sp.set_defaults(func=cmd_add)

    sp = sub.add_parser("update", help="Update task status, worker link, notes, or evidence")
    sp.add_argument("id", help="Task ID")
    sp.add_argument("--status", choices=VALID_STATUSES)
    sp.add_argument("--worker-thread", dest="worker_thread", default=None)
    sp.add_argument("--worker-link", dest="worker_link", default=None)
    sp.add_argument("--blocker", default=None)
    sp.add_argument("--evidence", default=None)
    sp.add_argument("--due", default=None)
    sp.add_argument("--acceptance", default=None)
    sp.add_argument("--note", default="")
    sp.add_argument("--force", action="store_true", help="Bypass dependency check")
    sp.set_defaults(func=cmd_update)

    sp = sub.add_parser("decide", help="Record a user decision and clear waiting_on_you")
    sp.add_argument("id", help="Task ID")
    sp.add_argument("decision", help="Decision text")
    sp.add_argument("--next-status", choices=VALID_STATUSES, default=None)
    sp.set_defaults(func=cmd_decide)

    sp = sub.add_parser("remember", help="Append a verified lesson or rule to .pm/MEMORY.md")
    sp.add_argument("category", help="Category (rule, lesson, decision, path, verify)")
    sp.add_argument("text", help="Concise, reusable entry")
    sp.add_argument("--source", default="", help="File, task ID, or evidence reference")
    sp.set_defaults(func=cmd_remember)

    sp = sub.add_parser("handoff", help="Update .pm/HANDOFF.md snapshot")
    sp.add_argument("--summary", default=None, help="Current project situation summary")
    sp.add_argument("--next", dest="next_steps", default=None, help="Immediate next steps")
    sp.set_defaults(func=cmd_handoff)

    sp = sub.add_parser("show", help="Show full JSON details for one task")
    sp.add_argument("id", help="Task ID")
    sp.set_defaults(func=cmd_show)

    sp = sub.add_parser("render", help="Re-render .pm/BOARD.md and .pm/HANDOFF.md")
    sp.set_defaults(func=cmd_render)

    return p


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
