#!/usr/bin/env python3
"""Stop hook: PM state-consistency guard for Claude Code and Antigravity.

Reads a JSON payload from stdin, auto-detects the harness, and fails open
(exits 0 without blocking) on any error. Reuses pm.py's render/check helpers
to silently auto-heal stale BOARD.md / HANDOFF.md and to remind an Active
Manager when orchestration ran without a write-through `pm.py` update.

Zero external dependencies; Python 3.11+.
"""

from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pm  # noqa: E402  (local helper module, same directory)

MAX_TRANSCRIPT_BYTES = 512 * 1024

MUTATING_COMMANDS = (
    "init", "takeover", "add", "update", "decide", "remember", "handoff",
    "compact-memory", "schedule",
)
PM_MUTATING_RE = re.compile(
    r"(?:pm\.py|\$PM_SCRIPT|\$\{PM_SCRIPT\}|\"\$PM_SCRIPT\")(?:\s+--\S+)*\s+("
    + "|".join(MUTATING_COMMANDS)
    + r")\b"
    r"|(?:Added task|Updated task|Recorded decision for|Scheduled patrol|Removed schedule) `[^`]+`"
    r"|Updated [^\n]*/\.pm/HANDOFF\.md"
    r"|Appended to [^\n]*/\.pm/MEMORY\.md"
)
ORCHESTRATION_RE = re.compile(
    r"delegate_task|invoke_subagent|t3_thread_launch|task_cancel|spawn_agent"
    r"|Delegated task "
)
WORKER_BRIEF_RE = re.compile(r"never edit `?\.pm", re.IGNORECASE)
TAKEOVER_RE = re.compile(r"pm\.py takeover|takeover --thread-id")

ANTIGRAVITY_KEYS = ("hookEventName", "continuationActive", "workspacePaths")
CLAUDE_KEYS = ("hook_event_name", "stop_hook_active", "session_id")


class Hook:
    """Harness-aware allow/remind helpers."""

    def __init__(self, payload: dict):
        self.payload = payload or {}
        has_antigravity = any(k in self.payload for k in ANTIGRAVITY_KEYS)
        has_claude = any(k in self.payload for k in CLAUDE_KEYS)
        self.antigravity = has_antigravity and not has_claude

    def allow(self) -> None:
        if self.antigravity:
            print(json.dumps({"decision": "allow"}))
        sys.exit(0)

    def remind(self, reason: str) -> None:
        if self.antigravity:
            print(json.dumps({"decision": "continue", "reason": reason}))
        else:
            print(json.dumps({"decision": "block", "reason": reason}))
        sys.exit(0)


def read_transcript_lines(path: str) -> list[str]:
    if not path:
        return []
    p = Path(path)
    if not p.is_file():
        return []
    size = p.stat().st_size
    with p.open("rb") as f:
        if size > MAX_TRANSCRIPT_BYTES:
            f.seek(size - MAX_TRANSCRIPT_BYTES)
        data = f.read()
    lines = data.decode("utf-8", errors="replace").splitlines()
    if size > MAX_TRANSCRIPT_BYTES and lines:
        lines = lines[1:]  # drop possibly-partial first line
    return lines


def parse_entries(lines: list[str]) -> list[dict | None]:
    entries: list[dict | None] = []
    for ln in lines:
        try:
            entry = json.loads(ln)
        except ValueError:
            entry = None
        entries.append(entry if isinstance(entry, dict) else None)
    return entries


def is_real_user_prompt(entry: dict | None) -> bool:
    """True for a genuine user prompt across Claude Code and Antigravity JSONL."""
    if not isinstance(entry, dict):
        return False
    etype = entry.get("type")
    # Antigravity transcript.jsonl user turn entries
    if etype in ("USER_INPUT", "user_message"):
        return True
    # Claude Code transcript.jsonl user entries (skip tool_result blocks)
    if etype != "user":
        return False
    msg = entry.get("message")
    if not isinstance(msg, dict):
        return False
    content = msg.get("content")
    if isinstance(content, str):
        return bool(content.strip())
    if isinstance(content, list):
        has_text = any(
            isinstance(b, dict) and b.get("type") == "text" for b in content
        )
        has_tool_result = any(
            isinstance(b, dict) and b.get("type") == "tool_result" for b in content
        )
        return has_text and not has_tool_result
    return False


def locate_root(cwd: str) -> Path | None:
    try:
        cur = Path(cwd).resolve()
    except (OSError, ValueError):
        return None
    for cand in (cur, *cur.parents):
        if (cand / ".pm" / "tasks.json").is_file():
            return cand
    return None


def auto_heal(root: Path, state: dict) -> None:
    """Silently re-render BOARD.md / HANDOFF.md when missing or stale."""
    try:
        t_mtime = pm.tasks_path(root).stat().st_mtime
        for path, render in (
            (pm.board_path(root), pm.render_board),
            (pm.handoff_path(root), pm.render_handoff),
        ):
            if not path.exists() or path.stat().st_mtime + 0.05 < t_mtime:
                render(root, state)
    except Exception:
        pass


def is_active_manager(state: dict, session_id: str, blob: str) -> bool:
    mgr = state.get("manager") or {}
    if session_id:
        if session_id in (mgr.get("session_ids") or []):
            return True
        if session_id == mgr.get("thread_id"):
            return True
    has_mutating = PM_MUTATING_RE.search(blob) is not None
    worker_brief = WORKER_BRIEF_RE.search(blob) is not None
    has_takeover = TAKEOVER_RE.search(blob) is not None
    # A delegated worker brief tells the worker to never edit .pm/ (and does
    # not register a takeover), so its transcript is not a manager transcript.
    if has_mutating and not (worker_brief and not has_takeover):
        return True
    return False


def entry_epoch(entry: dict | None) -> float | None:
    if not isinstance(entry, dict):
        return None
    for key in ("created_at", "timestamp", "updatedAt"):
        val = entry.get(key)
        if isinstance(val, str) and val:
            try:
                return datetime.fromisoformat(val.replace("Z", "+00:00")).timestamp()
            except ValueError:
                pass
    return None


def analyze_current_turn(
    root: Path, lines: list[str], entries: list[dict | None]
) -> tuple[bool, list[str]]:
    """Return (unsynced_orchestration, structural task warnings)."""
    last_user = -1
    for i, entry in enumerate(entries):
        if is_real_user_prompt(entry):
            last_user = i

    # Check both transcript evidence and filesystem mtime ground truth.
    latest_orch_idx = -1
    for idx in range(last_user + 1, len(lines)):
        if ORCHESTRATION_RE.search(lines[idx]):
            latest_orch_idx = idx

    if latest_orch_idx == -1:
        return False, []

    line_matches = list(ORCHESTRATION_RE.finditer(lines[latest_orch_idx]))
    after_orch_blob = "\n".join(
        [lines[latest_orch_idx][line_matches[-1].end():], *lines[latest_orch_idx + 1:]]
    )
    if PM_MUTATING_RE.search(after_orch_blob):
        return False, []

    orch_ts = entry_epoch(entries[latest_orch_idx])
    if orch_ts is not None:
        try:
            latest_pm_mtime = max(
                pm.tasks_path(root).stat().st_mtime,
                pm.memory_path(root).stat().st_mtime
                if pm.memory_path(root).exists()
                else 0.0,
            )
            if latest_pm_mtime >= orch_ts:
                return False, []
        except OSError:
            pass

    return True, []


def structural_warnings(root: Path, state: dict) -> list[str]:
    try:
        sync = pm.check_sync(root, state, fix=False)
    except Exception:
        return []
    return [
        w
        for w in sync.get("warnings", [])
        if w.startswith(("running_missing_worker", "waiting_missing_blocker"))
    ]


def run() -> None:
    raw = sys.stdin.read()
    try:
        payload = json.loads(raw) if raw.strip() else {}
    except ValueError:
        return  # unparseable payload -> fail open
    hook = Hook(payload)

    # Loop guards: never re-prompt on a continuation of our own block.
    if hook.antigravity:
        if payload.get("continuationActive") or payload.get(
            "terminationReason", "NO_TOOL_CALL"
        ) != "NO_TOOL_CALL":
            hook.allow()
    else:
        if payload.get("stop_hook_active"):
            hook.allow()

    if hook.antigravity:
        workspace = payload.get("workspacePaths") or []
        cwd = payload.get("cwd") or (workspace[0] if workspace else "")
        session_id = payload.get("conversationId") or ""
        transcript_path = payload.get("transcriptPath") or ""
    else:
        cwd = payload.get("cwd")
        session_id = payload.get("session_id") or ""
        transcript_path = payload.get("transcript_path") or ""

    if not cwd:
        hook.allow()
    root = locate_root(str(cwd))
    if root is None:
        hook.allow()

    state = pm.load_state(root)
    auto_heal(root, state)

    lines = read_transcript_lines(transcript_path)
    blob = "\n".join(lines)
    if not is_active_manager(state, session_id, blob):
        hook.allow()  # ordinary/worker sessions are immune

    entries = parse_entries(lines)
    unsynced, _ = analyze_current_turn(root, lines, entries)
    structural = structural_warnings(root, state)

    reasons: list[str] = []
    if unsynced:
        reasons.append(
            "Delegation/orchestration ran this turn without a follow-up `pm.py` "
            "write-through — update the task now, e.g. `pm.py update <id> "
            "--status running --worker-thread \"<tid>\" --worker-link \"<link>\"`."
        )
    for w in structural:
        kind, _, tid = w.partition(":")
        if kind == "running_missing_worker":
            reasons.append(
                f"Task `{tid}` is running without a recorded worker — run "
                f"`pm.py update {tid} --worker-thread \"<tid>\" --worker-link \"<link>\"`."
            )
        else:
            reasons.append(
                f"Task `{tid}` is waiting/blocked with an empty blocker — run "
                f"`pm.py update {tid} --blocker \"<concise question + options>\"`."
            )
    if reasons:
        hook.remind(" ".join(reasons))
    hook.allow()


def main() -> None:
    try:
        run()
    except SystemExit:
        raise
    except Exception:
        sys.exit(0)  # fail open


if __name__ == "__main__":
    main()
