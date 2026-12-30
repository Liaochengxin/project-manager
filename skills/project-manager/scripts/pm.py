#!/usr/bin/env python3
"""Per-project Manager CLI (zero external dependencies, Python 3.11+).

Stores persistent project state under `<project>/.pm/` so any disposable
T3 Code / LLM session can take over as the Project Manager without losing
memory, tasks, active worker links, or decisions.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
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

# Commands that mutate project state; when one runs, the harness session ID
# (CLI flag or CLAUDE_SESSION_ID / ANTIGRAVITY_CONVERSATION_ID) is recorded in
# state["manager"]["session_ids"] so pm_hook.py can identify the Active Manager.
MUTATING_COMMANDS = frozenset(
    {"init", "takeover", "add", "update", "decide", "remember", "handoff",
     "compact-memory", "schedule"}
)

MAX_SESSION_IDS = 10

MOUNT_START = "<!-- PM_MEMORY_MOUNT_START -->"
MOUNT_END = "<!-- PM_MEMORY_MOUNT_END -->"
AGENT_CONFIG_DIRS = (".agent", ".agents", ".claude", ".codex")
MOUNT_CANDIDATES = (
    ".agent/CLAUDE.md",
    ".agent/AGENTS.md",
    "CLAUDE.md",
    "AGENTS.md",
    "GEMINI.md",
    ".claude/CLAUDE.md",
    ".codex/AGENTS.md",
)

HOOK_KEY = "pm-state-sync"

MEMORY_ENTRY_RE = re.compile(
    r"^- \[(?P<ts>[^\]]+)\] \*\*(?P<cat>[^*]+)\*\*"
    r"(?:\s*\(`(?P<tag>[^`]*)`\))?:\s*(?P<rest>.*)$"
)
MEMORY_SOURCE_TAG_RE = re.compile(r"\s*_\([sS]ource:\s*([^)]*)\)_\s*")
MEMORY_GROUP_ORDER = ("rule", "verify", "path", "decision", "lesson")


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
    schedules = get_schedules(state)
    if schedules:
        ids = ", ".join(f"`{s['id']}`" for s in schedules)
        lines.append(f"- **Active Schedules**: {ids}")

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

    schedules = get_schedules(state)
    if schedules:
        lines.append("## Active Schedules")
        lines.append("")
        for s in schedules:
            tid = f" (thread `{s['thread_id']}`)" if s.get("thread_id") else ""
            spec = f" — spec: `{s['spec']}`" if s.get("spec") else ""
            lines.append(f"- `{s['id']}` {s['title']}{tid}{spec}")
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


# ---------------------------------------------------------------------------
# Manager session tracking (used by pm_hook.py to identify the Active Manager)
# ---------------------------------------------------------------------------


def record_manager_session(root: Path, session_id: str) -> None:
    """Track the most recent manager session IDs (max MAX_SESSION_IDS)."""
    if not session_id or not tasks_path(root).exists():
        return
    state = load_state(root)
    mgr = state.setdefault("manager", {})
    ids = mgr.setdefault("session_ids", [])
    changed = session_id not in ids or ids[-1] != session_id
    if session_id in ids:
        ids.remove(session_id)
    ids.append(session_id)
    del ids[:-MAX_SESSION_IDS]
    if changed:
        save_state(root, state)


def resolve_session_id(args: argparse.Namespace) -> str:
    return (
        getattr(args, "session_id", None)
        or os.environ.get("CLAUDE_SESSION_ID")
        or os.environ.get("ANTIGRAVITY_CONVERSATION_ID")
        or ""
    )


# ---------------------------------------------------------------------------
# CLAUDE.md / AGENTS.md auto-mount
# ---------------------------------------------------------------------------


def mount_block(rel_pm: str) -> str:
    return (
        f"{MOUNT_START}\n"
        f"## Project Memory (`{rel_pm}/`)\n"
        "\n"
        f"- Read `{rel_pm}/MEMORY.md` at session start for verified project rules, "
        "commands, and pitfalls.\n"
        f"- Treat `{rel_pm}/` as read-only in ordinary/worker threads; only the "
        "active Project Manager (`project-manager` skill) mutates "
        f"`{rel_pm}/` via `pm.py`.\n"
        f"{MOUNT_END}"
    )


def rel_pm_dir(root: Path, target: Path) -> str:
    """POSIX-relative path from the target file's directory to `<root>/.pm`."""
    parent = target.resolve().parent
    config_paths = {str(root / d) for d in AGENT_CONFIG_DIRS}
    if str(parent) == str(root) or str(parent) in config_paths:
        return ".pm"
    return os.path.relpath(root / ".pm", parent).replace(os.sep, "/")


def discover_mount_targets(root: Path, create: bool) -> list[Path]:
    existing: list[Path] = []
    seen: set[str] = set()
    for rel in MOUNT_CANDIDATES:
        p = root / rel
        if p.is_file():
            rp = str(p.resolve())
            if rp not in seen:
                seen.add(rp)
                existing.append(p)
    targets = list(existing)
    if create or not existing:
        base = root / ".agent" if (root / ".agent").is_dir() else root
        for name in ("CLAUDE.md", "AGENTS.md"):
            p = base / name
            rp = str(p.resolve())
            if rp not in seen:
                seen.add(rp)
                targets.append(p)
    return targets


def apply_mount(target: Path, root: Path) -> None:
    block = mount_block(rel_pm_dir(root, target))
    text = target.read_text(encoding="utf-8") if target.exists() else ""
    if MOUNT_START in text and MOUNT_END in text:
        pre = text[: text.index(MOUNT_START)]
        post = text[text.index(MOUNT_END) + len(MOUNT_END):]
        new_text = pre + block + post
    else:
        base = text
        if base and not base.endswith("\n\n"):
            base = base.rstrip("\n") + "\n\n"
        new_text = base + block + "\n"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(new_text, encoding="utf-8")


def apply_unmount(target: Path) -> bool:
    if not target.exists():
        return False
    text = target.read_text(encoding="utf-8")
    if MOUNT_START not in text or MOUNT_END not in text:
        return False
    pre = text[: text.index(MOUNT_START)].rstrip("\n")
    post = text[text.index(MOUNT_END) + len(MOUNT_END):].strip("\n")
    new_text = pre
    if post:
        new_text += "\n\n" + post
    if new_text:
        new_text += "\n"
    target.write_text(new_text, encoding="utf-8")
    return True


def _display_path(root: Path, p: Path) -> str:
    try:
        return p.relative_to(root).as_posix()
    except ValueError:
        return str(p)


def mount_targets_and_apply(root: Path, create: bool = True) -> list[str]:
    mounted = []
    for t in discover_mount_targets(root, create=create):
        apply_mount(t, root)
        mounted.append(_display_path(root, t))
    return mounted


# ---------------------------------------------------------------------------
# State-consistency checks (also reused by scripts/pm_hook.py and patrol)
# ---------------------------------------------------------------------------


def check_sync(root: Path, state: dict[str, Any], fix: bool = False) -> dict[str, Any]:
    warnings: list[str] = []
    fixed: list[str] = []
    t_mtime = tasks_path(root).stat().st_mtime
    for label, path, render in (
        ("board_stale", board_path(root), render_board),
        ("handoff_stale", handoff_path(root), render_handoff),
    ):
        if not path.exists() or path.stat().st_mtime + 0.05 < t_mtime:
            warnings.append(label)
            if fix:
                render(root, state)
                fixed.append(label)
    for t in state.get("tasks", []):
        if t.get("status") == "running" and not t.get("worker_thread_id") and not t.get("worker_link"):
            warnings.append(f"running_missing_worker:{t['id']}")
        if t.get("status") in ("waiting_on_you", "blocked") and not t.get("blocker"):
            warnings.append(f"waiting_missing_blocker:{t['id']}")
    return {"ok": not warnings, "fixed": fixed, "warnings": warnings}


# ---------------------------------------------------------------------------
# MEMORY.md compaction
# ---------------------------------------------------------------------------


def split_memory(text: str) -> tuple[str, str, list[str]]:
    """Split MEMORY.md into (head, tail, decisions-section lines).

    `head` is everything before `## Decisions & Lessons`; `tail` is everything
    from the next `## ` heading (exclusive of the section) to EOF.
    """
    lines = text.splitlines()
    start = None
    for i, ln in enumerate(lines):
        if ln.strip() == "## Decisions & Lessons":
            start = i
            break
    if start is None:
        return text, "", []
    end = len(lines)
    for j in range(start + 1, len(lines)):
        if lines[j].startswith("## "):
            end = j
            break
    return "\n".join(lines[:start]), "\n".join(lines[end:]), lines[start:end]


def parse_memory_entries(section_lines: list[str]) -> tuple[list[dict[str, Any]], list[str]]:
    entries: list[dict[str, Any]] = []
    other: list[str] = []
    for ln in section_lines:
        if ln.strip() == "## Decisions & Lessons" or not ln.strip():
            continue
        m = MEMORY_ENTRY_RE.match(ln)
        if not m:
            other.append(ln)
            continue
        body = m.group("rest")
        tags = [t.strip() for t in MEMORY_SOURCE_TAG_RE.findall(body)]
        clean_body = MEMORY_SOURCE_TAG_RE.sub("", body).strip()
        normalized = re.sub(r"\s+", " ", clean_body)
        entries.append(
            {
                "ts": m.group("ts"),
                "cat": m.group("cat"),
                "tag": m.group("tag") or "",
                "body": clean_body,
                "norm": normalized,
                "tags": tags,
            }
        )
    return entries, other


def _ts_sort_key(ts: str) -> str:
    try:
        return datetime.fromisoformat(ts).isoformat()
    except ValueError:
        return ts


def compact_entries(
    entries: list[dict[str, Any]], keep_decisions_per_task: int
) -> tuple[list[dict[str, Any]], int, int]:
    """Deduplicate identical entries and supersede old per-task decisions."""
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    order: list[tuple[str, str]] = []
    deduplicated = 0
    for e in entries:
        key = (e["cat"].lower(), e["norm"])
        if key in groups:
            deduplicated += 1
            old = groups[key]
            merged_tags = sorted(set(old["tags"]) | set(e["tags"]))
            newer = e if _ts_sort_key(e["ts"]) >= _ts_sort_key(old["ts"]) else old
            groups[key] = {**newer, "tags": merged_tags}
        else:
            groups[key] = dict(e)
            order.append(key)
    result = [groups[k] for k in order]

    superseded = 0
    by_task: dict[str, list[dict[str, Any]]] = {}
    for e in result:
        if e["cat"].lower() == "decision" and e["tag"]:
            by_task.setdefault(e["tag"], []).append(e)
    drop: set[int] = set()
    for lst in by_task.values():
        newest_first = sorted(lst, key=lambda e: _ts_sort_key(e["ts"]), reverse=True)
        for e in newest_first[max(keep_decisions_per_task, 0):]:
            drop.add(id(e))
            superseded += 1
    result = [e for e in result if id(e) not in drop]
    return result, deduplicated, superseded


def format_memory_entry(e: dict[str, Any]) -> str:
    src = f" (`{e['tag']}`)" if e["tag"] else ""
    body = e["body"]
    if e["tags"]:
        tag_text = " ".join(f"_(source: {t})_" for t in e["tags"])
        body = f"{body} {tag_text}".strip()
    return f"- [{e['ts']}] **{e['cat']}**{src}: {body}"


def render_memory_entries(
    entries: list[dict[str, Any]], other: list[str]
) -> list[str]:
    buckets: dict[str, list[dict[str, Any]]] = {}
    for e in entries:
        buckets.setdefault(e["cat"].lower(), []).append(e)
    out: list[str] = []
    for group in MEMORY_GROUP_ORDER:
        for e in buckets.pop(group, []):
            out.append(format_memory_entry(e))
    for group in list(buckets):
        for e in buckets.pop(group):
            out.append(format_memory_entry(e))
    out.extend(other)
    return out


def compact_memory_text(text: str, keep: int) -> tuple[str, dict[str, int]]:
    head, tail, section_lines = split_memory(text)
    entries, other = parse_memory_entries(section_lines)
    before = len(entries)
    result, deduplicated, superseded = compact_entries(entries, keep)
    entry_lines = render_memory_entries(result, other)
    new_section = "\n".join(["## Decisions & Lessons", ""] + entry_lines).rstrip("\n")
    parts: list[str] = []
    if head.strip():
        parts.append(head.rstrip("\n"))
    parts.append(new_section)
    if tail.strip("\n"):
        parts.append(tail.strip("\n"))
    stats = {
        "before_entries": before,
        "after_entries": len(result),
        "deduplicated": deduplicated,
        "superseded": superseded,
    }
    return "\n\n".join(parts) + "\n", stats


# ---------------------------------------------------------------------------
# Schedules (active T3 schedule_task metadata; survives manager handover)
# ---------------------------------------------------------------------------


def get_schedules(state: dict[str, Any]) -> list[dict[str, Any]]:
    sched = state.get("schedules") or {}
    return sorted(sched.values(), key=lambda s: (s.get("created_at", ""), s.get("id", "")))


# ---------------------------------------------------------------------------
# Timestamp parsing helpers (patrol)
# ---------------------------------------------------------------------------


def parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def cmd_init(args: argparse.Namespace) -> None:
    root = Path(args.root).resolve()
    pm_dir(root).mkdir(parents=True, exist_ok=True)
    if tasks_path(root).exists() and not args.force:
        state = load_state(root)
        render_board(root, state)
        if not handoff_path(root).exists():
            render_handoff(root, state)
        if args.mount:
            mount_targets_and_apply(root, create=True)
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
    mounted = mount_targets_and_apply(root, create=True) if args.mount else []
    payload = {
        "initialized": str(pm_dir(root)),
        "project": state["project"]["name"],
        "git_excluded": excluded,
    }
    if args.mount:
        payload["mounted"] = mounted
    print(json.dumps(payload, ensure_ascii=False))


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
    if args.session_id:
        ids = mgr.setdefault("session_ids", [])
        if args.session_id in ids:
            ids.remove(args.session_id)
        ids.append(args.session_id)
        del ids[:-MAX_SESSION_IDS]

    save_state(root, state)
    render_handoff(root, state)

    print(
        json.dumps(
            {
                "project": state["project"]["name"],
                "active_thread_id": mgr["thread_id"],
                "previous_thread_id": prev_id if prev_id != args.thread_id else None,
                "recommended_title": mgr["title"],
                "active_schedules": get_schedules(state),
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
                "active_schedules": get_schedules(state),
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


def cmd_mount(args: argparse.Namespace) -> None:
    root = Path(args.root).resolve()
    if args.targets:
        targets = [
            Path(t) if Path(t).is_absolute() else root / t for t in args.targets
        ]
    else:
        targets = discover_mount_targets(root, create=args.create)
    mounted: list[str] = []
    unmounted: list[str] = []
    for t in targets:
        if args.unmount:
            if apply_unmount(t):
                unmounted.append(_display_path(root, t))
        else:
            apply_mount(t, root)
            mounted.append(_display_path(root, t))
    print(
        json.dumps(
            {"mounted": mounted, "unmounted": unmounted},
            ensure_ascii=False,
        )
    )


def cmd_check_sync(args: argparse.Namespace) -> None:
    root = Path(args.root).resolve()
    state = load_state(root)
    print(json.dumps(check_sync(root, state, fix=args.fix), ensure_ascii=False))


# ---------------------------------------------------------------------------
# Stop-hook installation
# ---------------------------------------------------------------------------


def resolve_hook_script(user_scope: bool = False) -> Path:
    if user_scope:
        global_cand = (
            Path.home()
            / ".agents"
            / "skills"
            / "project-manager"
            / "scripts"
            / "pm_hook.py"
        )
        if global_cand.is_file():
            return global_cand
    return Path(__file__).resolve().parent / "pm_hook.py"


def hook_command(script: Path | None = None) -> str:
    target = script or resolve_hook_script(False)
    return f"python3 {shlex.quote(str(target))}"


def update_claude_settings(path: Path, command: str, uninstall: bool) -> bool:
    before = path.read_text(encoding="utf-8") if path.exists() else None
    data: dict[str, Any] = json.loads(before) if before else {}

    def is_our_entry(entry: Any) -> bool:
        if not isinstance(entry, dict):
            return False
        for h in entry.get("hooks", []) or []:
            if isinstance(h, dict) and (
                h.get("key") == HOOK_KEY
                or h.get("command") == command
                or "pm_hook.py" in str(h.get("command", ""))
            ):
                return True
        return False

    hooks = data.setdefault("hooks", {})
    stop = hooks.get("Stop", [])
    kept = [e for e in stop if not is_our_entry(e)]
    if not uninstall:
        kept.append(
            {
                "hooks": [
                    {"type": "command", "command": command, "timeout": 10}
                ],
            }
        )
    if kept:
        hooks["Stop"] = kept
    else:
        hooks.pop("Stop", None)
    if not hooks:
        data.pop("hooks", None)

    after = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    if after != (before or ""):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(after, encoding="utf-8")
        return True
    return False


def update_agent_hooks(path: Path, command: str, uninstall: bool) -> bool:
    """Update Antigravity hooks.json (top-level <hook-name> -> Stop: [handlers])."""
    before = path.read_text(encoding="utf-8") if path.exists() else None
    data: dict[str, Any] = json.loads(before) if before else {}
    # Clean up any legacy nested `hooks.pm-state-sync` shape if present.
    if isinstance(data.get("hooks"), dict) and HOOK_KEY in data["hooks"]:
        data["hooks"].pop(HOOK_KEY, None)
        if not data["hooks"]:
            data.pop("hooks", None)
    if uninstall:
        data.pop(HOOK_KEY, None)
    else:
        data[HOOK_KEY] = {
            "Stop": [
                {
                    "type": "command",
                    "command": command,
                    "timeout": 10,
                }
            ]
        }
    after = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    if after != (before or ""):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(after, encoding="utf-8")
        return True
    return False


def cmd_install_hooks(args: argparse.Namespace) -> None:
    root = Path(args.root).resolve()
    script = resolve_hook_script(user_scope=bool(args.user))
    command = hook_command(script)
    if args.user:
        scope = "user"
        targets = [
            (Path.home() / ".claude" / "settings.json", "claude"),
            (Path.home() / ".gemini" / "config" / "hooks.json", "agent"),
        ]
    else:
        scope = "project"
        agent_dir = root / ".agents"
        if not agent_dir.is_dir() and (root / ".agent").is_dir():
            agent_dir = root / ".agent"
        targets = [
            (root / ".claude" / "settings.local.json", "claude"),
            (agent_dir / "hooks.json", "agent"),
        ]
    updated: list[str] = []
    for path, kind in targets:
        if kind == "claude":
            changed = update_claude_settings(path, command, args.uninstall)
        else:
            changed = update_agent_hooks(path, command, args.uninstall)
        if changed:
            updated.append(str(path))
    print(
        json.dumps(
            {"scope": scope, "updated": updated, "hook_script": str(script)},
            ensure_ascii=False,
        )
    )


# ---------------------------------------------------------------------------
# compact-memory / schedule / patrol
# ---------------------------------------------------------------------------


def cmd_compact_memory(args: argparse.Namespace) -> None:
    root = Path(args.root).resolve()
    _ = load_state(root)
    mem = memory_path(root)
    if not mem.exists():
        raise SystemExit(f"Error: {mem} not found.")
    original = mem.read_text(encoding="utf-8")
    new_text, stats = compact_memory_text(original, args.keep_decisions_per_task)
    changed = new_text != original
    archived_to: str | None = None
    if changed and not args.dry_run:
        ts = datetime.now(SHANGHAI_TZ).strftime("%Y%m%d-%H%M%S")
        archive_dir = pm_dir(root) / "archive"
        archive_dir.mkdir(parents=True, exist_ok=True)
        archive = archive_dir / f"MEMORY-{ts}.md"
        archive.write_text(original, encoding="utf-8")
        archived_to = str(archive)
        mem.write_text(new_text, encoding="utf-8")
    print(
        json.dumps(
            {
                "changed": changed,
                "before_entries": stats["before_entries"],
                "after_entries": stats["after_entries"],
                "deduplicated": stats["deduplicated"],
                "superseded": stats["superseded"],
                "line_count": len(new_text.splitlines()),
                "archived_to": archived_to,
            },
            ensure_ascii=False,
        )
    )


def cmd_schedule(args: argparse.Namespace) -> None:
    root = Path(args.root).resolve()
    state = load_state(root)
    if args.action == "add":
        if not args.sid or not args.title:
            raise SystemExit("Error: `schedule add` requires <id> and <title>.")
        schedules = state.setdefault("schedules", {})
        if args.sid in schedules:
            raise SystemExit(f"Error: schedule `{args.sid}` already exists.")
        schedules[args.sid] = {
            "id": args.sid,
            "title": args.title,
            "spec": args.spec or "",
            "thread_id": args.thread_id or "",
            "created_at": now_iso(),
        }
        save_state(root, state)
        render_handoff(root, state)
        print(f"Scheduled patrol `{args.sid}`: {args.title}")
    elif args.action == "remove":
        if not args.sid:
            raise SystemExit("Error: `schedule remove` requires <id>.")
        schedules = state.setdefault("schedules", {})
        if args.sid not in schedules:
            raise SystemExit(f"Error: schedule `{args.sid}` not found.")
        del schedules[args.sid]
        save_state(root, state)
        render_handoff(root, state)
        print(f"Removed schedule `{args.sid}`")
    else:  # list
        print(json.dumps(get_schedules(state), indent=2, ensure_ascii=False))


def memory_health(root: Path, max_lines: int) -> dict[str, Any]:
    mem = memory_path(root)
    if not mem.exists():
        return {
            "line_count": 0,
            "entry_count": 0,
            "duplicate_count": 0,
            "needs_compaction": False,
        }
    text = mem.read_text(encoding="utf-8")
    _, _, section_lines = split_memory(text)
    entries, _ = parse_memory_entries(section_lines)
    _, deduplicated, _ = compact_entries(entries, 1)
    line_count = len(text.splitlines())
    return {
        "line_count": line_count,
        "entry_count": len(entries),
        "duplicate_count": deduplicated,
        "needs_compaction": line_count > max_lines or deduplicated > 0,
    }


def cmd_patrol(args: argparse.Namespace) -> None:
    root = Path(args.root).resolve()
    state = load_state(root)
    now = datetime.now(SHANGHAI_TZ)
    tasks = state.get("tasks", [])

    active_workers: list[dict[str, Any]] = []
    overdue_tasks: list[dict[str, Any]] = []
    for t in tasks:
        if t.get("status") in ("running", "in_review"):
            updated = parse_ts(t.get("updated_at"))
            age = round((now - updated).total_seconds() / 60, 1) if updated else None
            active_workers.append(
                {
                    "id": t["id"],
                    "title": t["title"],
                    "status": t["status"],
                    "worker_thread_id": t.get("worker_thread_id") or "",
                    "worker_link": t.get("worker_link") or "",
                    "age_minutes": age,
                    "is_stale": age is not None and age > args.stale_minutes,
                }
            )
        due = parse_ts(t.get("due"))
        if due and t.get("status") != "done" and due < now:
            overdue_tasks.append(
                {"id": t["id"], "title": t["title"], "due": t["due"]}
            )

    waiting = [
        {"id": t["id"], "title": t["title"], "blocker": t.get("blocker") or ""}
        for t in tasks
        if t.get("status") == "waiting_on_you"
    ]
    blocked = [
        {"id": t["id"], "title": t["title"], "blocker": t.get("blocker") or ""}
        for t in tasks
        if t.get("status") == "blocked"
    ]

    sync_check = check_sync(root, state, fix=args.refresh)
    schedules = get_schedules(state)

    recommended: list[str] = []
    for w in active_workers:
        if w["is_stale"]:
            recommended.append(
                f"Check stale worker for `{w['id']}` "
                f"(running {w['age_minutes']} min) via `t3_thread_read` before dispatching."
            )
    for o in overdue_tasks:
        recommended.append(f"Follow up overdue task `{o['id']}` (due {o['due']}).")
    if waiting:
        recommended.append(
            "Resolve waiting_on_you blockers with the user (`pm.py decide <id> \"...\"`)."
        )
    if blocked:
        recommended.append("Unblock or re-scope blocked tasks.")
    for warning in sync_check["warnings"]:
        if warning.startswith("running_missing_worker:"):
            tid = warning.split(":", 1)[1]
            recommended.append(
                f"Record the worker for running task `{tid}` "
                "(`pm.py update <id> --worker-thread ... --worker-link ...`)."
            )
        elif warning.startswith("waiting_missing_blocker:"):
            tid = warning.split(":", 1)[1]
            recommended.append(
                f"Set the blocker text for task `{tid}` (`pm.py update <id> --blocker \"...\"`)."
            )
    mh = memory_health(root, args.memory_max_lines)
    if mh["needs_compaction"]:
        recommended.append(
            "Run `pm.py compact-memory` to deduplicate MEMORY.md."
        )
    if not recommended:
        recommended.append("No action needed — project state is healthy.")

    print(
        json.dumps(
            {
                "active_workers": active_workers,
                "overdue_tasks": overdue_tasks,
                "waiting_on_you": waiting,
                "blocked": blocked,
                "sync_check": sync_check,
                "memory_health": mh,
                "schedules": schedules,
                "recommended_actions": recommended,
            },
            indent=2,
            ensure_ascii=False,
        )
    )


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
    sp.add_argument(
        "--mount",
        action="store_true",
        help="Also mount the PM memory pointer block into CLAUDE.md/AGENTS.md",
    )
    sp.set_defaults(func=cmd_init)

    sp = sub.add_parser("takeover", help="Register current thread as active Manager")
    sp.add_argument("--thread-id", required=True, help="Current T3 thread ID")
    sp.add_argument("--link", default="", help="Verbatim T3 thread markdown link")
    sp.add_argument("--title", default="", help="Manager thread title")
    sp.add_argument(
        "--session-id",
        dest="session_id",
        default="",
        help="Harness session ID (Stop-hook manager identification)",
    )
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

    sp = sub.add_parser(
        "mount", help="Mount the PM memory pointer block into CLAUDE.md/AGENTS.md"
    )
    sp.add_argument(
        "--target",
        dest="targets",
        action="append",
        default=None,
        help="Explicit target file (relative to project root); repeatable",
    )
    sp.add_argument(
        "--create",
        action="store_true",
        help="Also create the default CLAUDE.md/AGENTS.md targets",
    )
    sp.add_argument(
        "--unmount",
        action="store_true",
        help="Remove the PM memory mount block instead of adding it",
    )
    sp.set_defaults(func=cmd_mount)

    sp = sub.add_parser(
        "check-sync", help="Verify BOARD.md/HANDOFF.md freshness and task metadata"
    )
    sp.add_argument(
        "--fix", action="store_true", help="Re-render stale BOARD.md/HANDOFF.md"
    )
    sp.set_defaults(func=cmd_check_sync)

    sp = sub.add_parser(
        "install-hooks", help="Install or remove the pm_hook.py Stop hook"
    )
    group = sp.add_mutually_exclusive_group()
    group.add_argument(
        "--user", action="store_true", help="Install into user-level config"
    )
    group.add_argument(
        "--project", action="store_true", help="Install into project-level config (default)"
    )
    sp.add_argument(
        "--uninstall", action="store_true", help="Remove the hook instead of installing it"
    )
    sp.set_defaults(func=cmd_install_hooks)

    sp = sub.add_parser(
        "compact-memory", help="Deduplicate and supersede entries in .pm/MEMORY.md"
    )
    sp.add_argument(
        "--dry-run", dest="dry_run", action="store_true", help="Report without writing"
    )
    sp.add_argument(
        "--keep-decisions-per-task",
        dest="keep_decisions_per_task",
        type=int,
        default=1,
        help="Keep N newest decisions per task ID (default: 1)",
    )
    sp.set_defaults(func=cmd_compact_memory)

    sp = sub.add_parser("schedule", help="Manage active scheduled patrol metadata")
    sp.add_argument("action", choices=("add", "list", "remove"))
    sp.add_argument("sid", nargs="?", default=None, help="Schedule ID")
    sp.add_argument("title", nargs="?", default=None, help="Schedule title (add)")
    sp.add_argument("--spec", default="", help="Prompt/spec of the scheduled task")
    sp.add_argument("--thread-id", dest="thread_id", default="", help="T3 schedule thread ID")
    sp.set_defaults(func=cmd_schedule)

    sp = sub.add_parser(
        "patrol", help="Sweep workers, overdue/waiting tasks, sync, memory, schedules"
    )
    sp.add_argument(
        "--stale-minutes", dest="stale_minutes", type=int, default=120,
        help="Worker age above which it is flagged stale (default: 120)",
    )
    sp.add_argument(
        "--memory-max-lines", dest="memory_max_lines", type=int, default=120,
        help="MEMORY.md lines above which compaction is recommended (default: 120)",
    )
    sp.add_argument(
        "--refresh", action="store_true", help="Auto-fix stale BOARD.md/HANDOFF.md"
    )
    sp.set_defaults(func=cmd_patrol)

    return p


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command in MUTATING_COMMANDS:
        root = Path(args.root).resolve()
        record_manager_session(root, resolve_session_id(args))
    args.func(args)


if __name__ == "__main__":
    main()
