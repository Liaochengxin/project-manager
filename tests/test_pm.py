#!/usr/bin/env python3
"""Comprehensive unittest suite for the project-manager skill.

Covers the original CLI surface (backward compatibility) plus the new
mount / check-sync / pm_hook / install-hooks / compact-memory / schedule /
patrol features. Pure standard library; each test uses a throwaway temp dir.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

_PARENT = Path(__file__).resolve().parents[1]
SKILL_DIR = (
    _PARENT / "skills" / "project-manager"
    if (_PARENT / "skills" / "project-manager" / "scripts" / "pm.py").is_file()
    else _PARENT
)
PM = SKILL_DIR / "scripts" / "pm.py"
PM_HOOK = SKILL_DIR / "scripts" / "pm_hook.py"

MOUNT_START = "<!-- PM_MEMORY_MOUNT_START -->"
MOUNT_END = "<!-- PM_MEMORY_MOUNT_END -->"


def run_pm(root: Path, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    full_env = dict(os.environ)
    full_env.pop("CLAUDE_SESSION_ID", None)
    full_env.pop("ANTIGRAVITY_CONVERSATION_ID", None)
    if env:
        full_env.update(env)
    return subprocess.run(
        [sys.executable, str(PM), "--root", str(root), *args],
        capture_output=True,
        text=True,
        env=full_env,
    )


def run_hook(payload: dict) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(PM_HOOK)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        timeout=60,
    )


def json_out(proc: subprocess.CompletedProcess) -> dict:
    return json.loads(proc.stdout)


class ProjectTestCase(unittest.TestCase):
    """Base: a throwaway initialized project per test."""

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="pm-test-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        proc = run_pm(self.root, "init", "demo")
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def pm_dir(self) -> Path:
        return self.root / ".pm"

    def state(self) -> dict:
        return json.loads((self.pm_dir() / "tasks.json").read_text())

    def write_state(self, mutate) -> None:
        data = self.state()
        mutate(data)
        (self.pm_dir() / "tasks.json").write_text(json.dumps(data, indent=2) + "\n")

    def touch(self, rel: str, mtime: float) -> None:
        os.utime(self.root / rel, (mtime, mtime))


class BackwardCompatTests(ProjectTestCase):
    def test_init_creates_canonical_files(self) -> None:
        for name in ("tasks.json", "MEMORY.md", "BOARD.md", "HANDOFF.md"):
            self.assertTrue((self.pm_dir() / name).is_file(), name)
        self.assertIn("## Decisions & Lessons", (self.pm_dir() / "MEMORY.md").read_text())

    def test_init_json_shape(self) -> None:
        root2 = Path(tempfile.mkdtemp(prefix="pm-init-"))
        self.addCleanup(shutil.rmtree, root2, True)
        out = json_out(run_pm(root2, "init", "fresh", "--goal", "g"))
        self.assertEqual(out["project"], "fresh")
        self.assertFalse(out["git_excluded"])
        self.assertIn("initialized", out)
        self.assertNotIn("mounted", out)  # bare init output unchanged

    def test_init_already_initialized_output(self) -> None:
        proc = run_pm(self.root, "init", "demo")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("Already initialized", proc.stdout)

    def test_takeover_json_shape(self) -> None:
        out = json_out(run_pm(self.root, "takeover", "--thread-id", "t-1", "--title", "PM · demo"))
        self.assertEqual(out["active_thread_id"], "t-1")
        self.assertIsNone(out["previous_thread_id"])
        self.assertEqual(out["recommended_title"], "PM · demo")
        self.assertIn("active_schedules", out)

    def test_takeover_records_previous(self) -> None:
        run_pm(self.root, "takeover", "--thread-id", "t-1")
        out = json_out(run_pm(self.root, "takeover", "--thread-id", "t-2"))
        self.assertEqual(out["previous_thread_id"], "t-1")
        ho = (self.pm_dir() / "HANDOFF.md").read_text()
        self.assertIn("`t-2`", ho)
        self.assertIn("`t-1`", ho)

    def test_status_json_shape(self) -> None:
        run_pm(self.root, "add", "t1", "Task one")
        out = json_out(run_pm(self.root, "status"))
        for key in ("project", "manager", "updated_at", "files", "counts",
                    "waiting_on_you", "blocked", "in_review", "running",
                    "active_schedules"):
            self.assertIn(key, out)
        self.assertEqual(out["counts"]["todo"], 1)
        self.assertEqual(out["files"]["board"], str((self.pm_dir() / "BOARD.md").resolve()))

    def test_add_update_show_workflow(self) -> None:
        run_pm(self.root, "add", "t1", "Task one", "--acceptance", "tests pass")
        run_pm(self.root, "update", "t1", "--status", "running",
               "--worker-thread", "w-1", "--note", "dispatched")
        out = json_out(run_pm(self.root, "show", "t1"))
        self.assertEqual(out["status"], "running")
        self.assertEqual(out["worker_thread_id"], "w-1")
        self.assertEqual(out["notes"][-1]["text"], "dispatched")
        board = (self.pm_dir() / "BOARD.md").read_text()
        self.assertIn("worker: `w-1`", board)
        self.assertIn("dispatched", board)

    def test_update_dependency_guard(self) -> None:
        run_pm(self.root, "add", "a", "First")
        run_pm(self.root, "add", "b", "Second", "--after", "a")
        proc = run_pm(self.root, "update", "b", "--status", "running")
        self.assertNotEqual(proc.returncode, 0)
        proc = run_pm(self.root, "update", "b", "--status", "running", "--force")
        self.assertEqual(proc.returncode, 0)

    def test_update_rejects_bad_status(self) -> None:
        run_pm(self.root, "add", "t1", "One")
        proc = run_pm(self.root, "update", "t1", "--status", "bogus")
        self.assertNotEqual(proc.returncode, 0)

    def test_decide_clears_blocker_and_records_memory(self) -> None:
        run_pm(self.root, "add", "t1", "One")
        run_pm(self.root, "update", "t1", "--status", "waiting_on_you",
               "--blocker", "pick A or B?")
        proc = run_pm(self.root, "decide", "t1", "Go with A")
        self.assertEqual(proc.returncode, 0)
        task = json_out(run_pm(self.root, "show", "t1"))
        self.assertEqual(task["blocker"], "")
        self.assertEqual(task["status"], "todo")
        mem = (self.pm_dir() / "MEMORY.md").read_text()
        self.assertIn("**decision** (`t1`): Go with A", mem)

    def test_remember_appends_entry(self) -> None:
        proc = run_pm(self.root, "remember", "lesson",
                      "Never run X as root", "--source", "t1")
        self.assertEqual(proc.returncode, 0)
        mem = (self.pm_dir() / "MEMORY.md").read_text()
        self.assertIn("**lesson**: Never run X as root _(source: t1)_", mem)

    def test_handoff_updates_snapshot(self) -> None:
        proc = run_pm(self.root, "handoff", "--summary", "all good", "--next", "ship it")
        self.assertEqual(proc.returncode, 0)
        ho = (self.pm_dir() / "HANDOFF.md").read_text()
        self.assertIn("all good", ho)
        self.assertIn("ship it", ho)

    def test_render(self) -> None:
        proc = run_pm(self.root, "render")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("BOARD.md", proc.stdout)
        self.assertIn("HANDOFF.md", proc.stdout)

    def test_task_not_found_error(self) -> None:
        proc = run_pm(self.root, "show", "nope")
        self.assertNotEqual(proc.returncode, 0)


class SessionTrackingTests(ProjectTestCase):
    def test_takeover_session_id_recorded(self) -> None:
        run_pm(self.root, "takeover", "--thread-id", "t-1", "--session-id", "s-1")
        mgr = self.state()["manager"]
        self.assertEqual(mgr["session_ids"], ["s-1"])

    def test_session_ids_capped_at_ten(self) -> None:
        for i in range(15):
            run_pm(self.root, "remember", "rule", f"r{i}",
                   env={"CLAUDE_SESSION_ID": f"s-{i}"})
        ids = self.state()["manager"]["session_ids"]
        self.assertEqual(len(ids), 10)
        self.assertEqual(ids[-1], "s-14")
        self.assertNotIn("s-0", ids)

    def test_antigravity_env_var_recorded(self) -> None:
        run_pm(self.root, "remember", "rule", "x",
               env={"ANTIGRAVITY_CONVERSATION_ID": "conv-9"})
        self.assertIn("conv-9", self.state()["manager"]["session_ids"])


class MountTests(ProjectTestCase):
    def test_mount_appends_block_to_existing_file(self) -> None:
        (self.root / "CLAUDE.md").write_text("# My Project\n\nSome docs.\n")
        out = json_out(run_pm(self.root, "mount"))
        self.assertEqual(out["mounted"], ["CLAUDE.md"])
        text = (self.root / "CLAUDE.md").read_text()
        self.assertIn("Some docs.", text)
        self.assertIn("## Project Memory (`.pm/`)", text)
        self.assertIn("Read `.pm/MEMORY.md` at session start", text)
        self.assertIn(MOUNT_START, text)
        self.assertIn(MOUNT_END, text)
        self.assertEqual(out["unmounted"], [])

    def test_mount_is_idempotent(self) -> None:
        (self.root / "CLAUDE.md").write_text("# P\n")
        run_pm(self.root, "mount")
        run_pm(self.root, "mount")
        text = (self.root / "CLAUDE.md").read_text()
        self.assertEqual(text.count(MOUNT_START), 1)
        self.assertEqual(text.count(MOUNT_END), 1)

    def test_mount_replaces_existing_block_in_place(self) -> None:
        target = self.root / "CLAUDE.md"
        target.write_text("# P\n")
        run_pm(self.root, "mount")
        first = target.read_text()
        self.assertEqual(first.index("# P"), 0)
        run_pm(self.root, "mount")
        self.assertEqual(target.read_text(), first)

    def test_mount_target_subdir_relpath(self) -> None:
        (self.root / "hza").mkdir()
        out = json_out(run_pm(self.root, "mount", "--target", "hza/CLAUDE.md"))
        self.assertEqual(out["mounted"], ["hza/CLAUDE.md"])
        text = (self.root / "hza" / "CLAUDE.md").read_text()
        self.assertIn("## Project Memory (`../.pm/`)", text)
        self.assertIn("../.pm/MEMORY.md", text)

    def test_mount_config_dir_target_uses_dot_pm(self) -> None:
        (self.root / ".claude").mkdir()
        run_pm(self.root, "mount", "--target", ".claude/CLAUDE.md")
        text = (self.root / ".claude" / "CLAUDE.md").read_text()
        self.assertIn("## Project Memory (`.pm/`)", text)

    def test_mount_unmount_preserves_surroundings(self) -> None:
        target = self.root / "CLAUDE.md"
        target.write_text("# Header\n\nBody text.\n")
        run_pm(self.root, "mount")
        out = json_out(run_pm(self.root, "mount", "--unmount"))
        self.assertEqual(out["unmounted"], ["CLAUDE.md"])
        text = target.read_text()
        self.assertNotIn(MOUNT_START, text)
        self.assertNotIn(MOUNT_END, text)
        self.assertIn("# Header", text)
        self.assertIn("Body text.", text)
        # Unmount again is a no-op.
        out = json_out(run_pm(self.root, "mount", "--unmount"))
        self.assertEqual(out["unmounted"], [])

    def test_mount_symlink_deduplication(self) -> None:
        (self.root / ".agent").mkdir()
        (self.root / ".agent" / "CLAUDE.md").write_text("# agent\n")
        (self.root / ".claude").mkdir()
        os.symlink("../.agent/CLAUDE.md", self.root / ".claude" / "CLAUDE.md")
        out = json_out(run_pm(self.root, "mount"))
        self.assertEqual(out["mounted"], [".agent/CLAUDE.md"])
        agent = (self.root / ".agent" / "CLAUDE.md").read_text()
        self.assertEqual(agent.count(MOUNT_START), 1)
        # The symlink itself must NOT be replaced by a regular file.
        self.assertTrue((self.root / ".claude" / "CLAUDE.md").is_symlink())
        self.assertIn(MOUNT_START, (self.root / ".claude" / "CLAUDE.md").read_text())

    def test_mount_creates_root_defaults(self) -> None:
        out = json_out(run_pm(self.root, "mount"))
        self.assertEqual(sorted(out["mounted"]), ["AGENTS.md", "CLAUDE.md"])
        for name in ("CLAUDE.md", "AGENTS.md"):
            self.assertIn(MOUNT_START, (self.root / name).read_text())

    def test_mount_create_uses_agent_dir_when_present(self) -> None:
        (self.root / ".agent").mkdir()
        out = json_out(run_pm(self.root, "mount", "--create"))
        mounted = sorted(out["mounted"])
        self.assertEqual(mounted, [".agent/AGENTS.md", ".agent/CLAUDE.md"])
        self.assertIn(MOUNT_START, (self.root / ".agent" / "CLAUDE.md").read_text())

    def test_mount_no_create_leaves_absent_files_alone(self) -> None:
        (self.root / "AGENTS.md").write_text("# agents\n")
        out = json_out(run_pm(self.root, "mount"))
        self.assertEqual(out["mounted"], ["AGENTS.md"])
        self.assertFalse((self.root / "CLAUDE.md").exists())

    def test_init_mount_flag(self) -> None:
        root2 = Path(tempfile.mkdtemp(prefix="pm-mount-init-"))
        self.addCleanup(shutil.rmtree, root2, True)
        out = json_out(run_pm(root2, "init", "m", "--mount"))
        self.assertIn("mounted", out)
        self.assertEqual(sorted(out["mounted"]), ["AGENTS.md", "CLAUDE.md"])
        self.assertIn(MOUNT_START, (root2 / "CLAUDE.md").read_text())

    def test_init_bare_does_not_mount(self) -> None:
        root2 = Path(tempfile.mkdtemp(prefix="pm-nomount-"))
        self.addCleanup(shutil.rmtree, root2, True)
        out = json_out(run_pm(root2, "init", "n"))
        self.assertNotIn("mounted", out)
        self.assertFalse((root2 / "CLAUDE.md").exists())


class CheckSyncTests(ProjectTestCase):
    def test_fresh_project_is_ok(self) -> None:
        out = json_out(run_pm(self.root, "check-sync"))
        self.assertTrue(out["ok"])
        self.assertEqual(out["warnings"], [])
        self.assertEqual(out["fixed"], [])

    def test_board_stale_detected_and_fixed(self) -> None:
        time.sleep(0.02)
        self.touch(".pm/BOARD.md", time.time() - 60)
        out = json_out(run_pm(self.root, "check-sync"))
        self.assertFalse(out["ok"])
        self.assertIn("board_stale", out["warnings"])
        out = json_out(run_pm(self.root, "check-sync", "--fix"))
        self.assertIn("board_stale", out["fixed"])
        out = json_out(run_pm(self.root, "check-sync"))
        self.assertTrue(out["ok"])

    def test_missing_handoff_detected(self) -> None:
        (self.pm_dir() / "HANDOFF.md").unlink()
        out = json_out(run_pm(self.root, "check-sync", "--fix"))
        self.assertIn("handoff_stale", out["fixed"])
        self.assertTrue((self.pm_dir() / "HANDOFF.md").is_file())

    def test_running_missing_worker_warning(self) -> None:
        run_pm(self.root, "add", "t1", "One")
        run_pm(self.root, "update", "t1", "--status", "running")
        out = json_out(run_pm(self.root, "check-sync"))
        self.assertFalse(out["ok"])
        self.assertIn("running_missing_worker:t1", out["warnings"])

    def test_worker_link_satisfies_running_check(self) -> None:
        run_pm(self.root, "add", "t1", "One")
        run_pm(self.root, "update", "t1", "--status", "running",
               "--worker-link", "[w](http://x)")
        out = json_out(run_pm(self.root, "check-sync"))
        self.assertTrue(out["ok"])

    def test_waiting_missing_blocker_warning(self) -> None:
        run_pm(self.root, "add", "t1", "One")
        self.write_state(lambda d: d["tasks"][0].__setitem__("status", "waiting_on_you"))
        out = json_out(run_pm(self.root, "check-sync"))
        self.assertIn("waiting_missing_blocker:t1", out["warnings"])
        self.assertFalse(out["ok"])


def make_transcript(root: Path, lines: list[dict]) -> str:
    path = root / "transcript.jsonl"
    path.write_text("".join(json.dumps(e) + "\n" for e in lines))
    return str(path)


def user_prompt(text: str) -> dict:
    return {"type": "user", "message": {"role": "user", "content": text}}


def tool_result_entry(content: str) -> dict:
    # Claude Code echoes tool results as type=user with tool_result blocks.
    return {
        "type": "user",
        "message": {
            "role": "user",
            "content": [{"type": "tool_result", "content": content}],
        },
    }


def assistant_text(text: str) -> dict:
    return {"type": "assistant", "message": {"role": "assistant", "content": text}}


class HookTests(ProjectTestCase):
    def claude_payload(self, transcript: str | None = None, session: str = "",
                       **extra) -> dict:
        payload = {"cwd": str(self.root), "session_id": session}
        if transcript:
            payload["transcript_path"] = transcript
        payload.update(extra)
        return payload

    def register_manager(self, session: str = "sess-1") -> None:
        proc = run_pm(self.root, "takeover", "--thread-id", "mgr-1",
                      "--session-id", session)
        self.assertEqual(proc.returncode, 0)

    def test_no_pm_dir_fails_open_allow(self) -> None:
        bare = Path(tempfile.mkdtemp(prefix="pm-bare-"))
        self.addCleanup(shutil.rmtree, bare, True)
        proc = run_hook({"cwd": str(bare), "session_id": "s"})
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "")

    def test_worker_brief_transcript_is_immune(self) -> None:
        tr = make_transcript(self.root, [
            user_prompt("Do the thing. Never edit `.pm/` directly. "
                        "Run `pm.py update t1 --status running` if asked... (not allowed)."),
            assistant_text("Understood, I will never edit .pm/."),
        ])
        proc = run_hook(self.claude_payload(tr))
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "")

    def test_stop_hook_active_loop_guard(self) -> None:
        self.register_manager()
        proc = run_hook(self.claude_payload(stop_hook_active=True))
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "")

    def test_ordinary_session_without_manager_evidence_allows(self) -> None:
        tr = make_transcript(self.root, [
            user_prompt("just chat"),
            assistant_text("sure"),
        ])
        proc = run_hook(self.claude_payload(tr, session="random-session"))
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "")

    def test_manager_unsynced_orchestration_blocks(self) -> None:
        self.register_manager()
        run_pm(self.root, "add", "t1", "One")
        tr = make_transcript(self.root, [
            user_prompt("delegate the analysis"),
            assistant_text("Calling delegate_task now"),
        ])
        proc = run_hook(self.claude_payload(tr, session="sess-1"))
        self.assertEqual(proc.returncode, 0)
        out = json.loads(proc.stdout)
        self.assertEqual(out["decision"], "block")
        self.assertIn("pm.py", out["reason"])

    def test_manager_synced_orchestration_allows(self) -> None:
        self.register_manager()
        run_pm(self.root, "add", "t1", "One")
        tr = make_transcript(self.root, [
            user_prompt("delegate it"),
            assistant_text("run delegate_task"),
            tool_result_entry("spawned worker"),
            assistant_text("ran pm.py update t1 --status running"),
        ])
        proc = run_hook(self.claude_payload(tr, session="sess-1"))
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "")

    def test_manager_synced_via_shell_var_or_stdout_allows(self) -> None:
        self.register_manager()
        run_pm(self.root, "add", "t1", "One")
        tr = make_transcript(self.root, [
            user_prompt("delegate it"),
            assistant_text("run delegate_task"),
            tool_result_entry('python3 "$PM_SCRIPT" update t1 --status running\nUpdated task `t1` -> running'),
        ])
        proc = run_hook(self.claude_payload(tr, session="sess-1"))
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "")

    def test_tool_result_user_entries_are_not_prompts(self) -> None:
        # The only real prompt predates the tool_result+orchestration; the
        # hook must still flag the turn as unsynced.
        self.register_manager()
        tr = make_transcript(self.root, [
            user_prompt("start"),
            assistant_text("ran pm.py status"),
            tool_result_entry("ok"),
            assistant_text("now invoke delegate_task for t1"),
        ])
        proc = run_hook(self.claude_payload(tr, session="sess-1"))
        out = json.loads(proc.stdout)
        self.assertEqual(out["decision"], "block")

    def test_structural_warning_blocks_manager(self) -> None:
        self.register_manager()
        run_pm(self.root, "add", "t1", "One")
        run_pm(self.root, "update", "t1", "--status", "running")  # no worker info
        tr = make_transcript(self.root, [user_prompt("go")])
        proc = run_hook(self.claude_payload(tr, session="sess-1"))
        out = json.loads(proc.stdout)
        self.assertEqual(out["decision"], "block")
        self.assertIn("t1", out["reason"])

    def test_structural_warning_spares_worker(self) -> None:
        run_pm(self.root, "add", "t1", "One")
        run_pm(self.root, "update", "t1", "--status", "running")
        tr = make_transcript(self.root, [
            user_prompt("Worker brief: never edit `.pm/`; do the work."),
        ])
        proc = run_hook(self.claude_payload(tr, session="worker-x"))
        self.assertEqual(proc.stdout, "")

    def test_silent_auto_heal_renders_stale_board(self) -> None:
        self.register_manager()
        run_pm(self.root, "add", "t1", "One")
        time.sleep(0.02)
        self.touch(".pm/BOARD.md", time.time() - 60)
        tr = make_transcript(self.root, [
            user_prompt("hi"),
            assistant_text("ran pm.py status"),
        ])
        proc = run_hook(self.claude_payload(tr, session="sess-1"))
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "")
        board = (self.pm_dir() / "BOARD.md").read_text()
        self.assertIn("One", board)

    def test_antigravity_continue_on_unsynced(self) -> None:
        self.register_manager()
        run_pm(self.root, "add", "t1", "One")
        tr = make_transcript(self.root, [
            user_prompt("delegate"),
            assistant_text("delegate_task it"),
        ])
        payload = {
            "hookEventName": "Stop",
            "cwd": str(self.root),
            "conversationId": "sess-1",
            "transcriptPath": tr,
        }
        proc = run_hook(payload)
        out = json.loads(proc.stdout)
        self.assertEqual(out["decision"], "continue")
        self.assertIn("pm.py", out["reason"])

    def test_antigravity_user_input_scopes_to_latest_turn(self) -> None:
        self.register_manager()
        run_pm(self.root, "add", "t1", "One")
        tr = make_transcript(self.root, [
            {"type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "turn 1 delegate"},
            {"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "delegate_task"}]},
            # Turn 1 had unsynced delegation, but Turn 2 is a plain question with no delegation:
            {"type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "turn 2 status question"},
            {"type": "PLANNER_RESPONSE", "content": "Everything looks fine."},
        ])
        payload = {
            "hookEventName": "Stop",
            "cwd": str(self.root),
            "conversationId": "sess-1",
            "transcriptPath": tr,
        }
        proc = run_hook(payload)
        self.assertEqual(json.loads(proc.stdout), {"decision": "allow"})

    def test_antigravity_loop_guard_allows(self) -> None:
        self.register_manager()
        payload = {
            "hookEventName": "Stop",
            "cwd": str(self.root),
            "conversationId": "sess-1",
            "continuationActive": True,
        }
        proc = run_hook(payload)
        self.assertEqual(json.loads(proc.stdout), {"decision": "allow"})

    def test_antigravity_allow_output(self) -> None:
        payload = {
            "hookEventName": "Stop",
            "workspacePaths": [str(self.root)],
            "conversationId": "nobody",
        }
        proc = run_hook(payload)
        self.assertEqual(json.loads(proc.stdout), {"decision": "allow"})

    def test_unparseable_stdin_fails_open(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(PM_HOOK)],
            input="not json at all",
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0)

    def test_manager_thread_id_session_matches(self) -> None:
        run_pm(self.root, "takeover", "--thread-id", "mgr-1")
        tr = make_transcript(self.root, [user_prompt("go")])
        proc = run_hook(self.claude_payload(tr, session="mgr-1"))
        # Manager session, no orchestration, no structural warnings -> allow.
        self.assertEqual(proc.stdout, "")


class CompactMemoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="pm-compact-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        run_pm(self.root, "init", "c")

    def mem(self) -> Path:
        return self.root / ".pm" / "MEMORY.md"

    def write_mem(self, text: str) -> None:
        self.mem().write_text(text)

    SAMPLE = (
        "# Project Memory — demo\n\n"
        "## Standing Instructions\n\n"
        "- Keep secrets out.\n\n"
        "## Decisions & Lessons\n\n"
        "- [2026-01-01T08:00:00+08:00] **rule**: Always verify tests.\n"
        "- [2026-01-02T08:00:00+08:00] **rule**: Always verify tests. _(source: t1)_\n"
        "- [2026-01-03T08:00:00+08:00] **decision** (`t1`): use plan A\n"
        "- [2026-01-04T08:00:00+08:00] **decision** (`t1`): use plan B\n"
        "- [2026-01-05T08:00:00+08:00] **lesson**: GPR needs rebinning.\n"
        "- [2026-01-06T08:00:00+08:00] **path**: data lives in /data/hza\n"
        "- [2026-01-07T08:00:00+08:00] **verify**: python3 -m unittest\n"
        "- free-form note that is not a bullet entry\n"
        "\n"
        "## Later Section\n\n"
        "- Preserve me verbatim.\n"
    )

    def test_dedup_merges_source_tags_keeps_latest(self) -> None:
        self.write_mem(self.SAMPLE)
        out = json_out(run_pm(self.root, "compact-memory"))
        self.assertTrue(out["changed"])
        self.assertEqual(out["before_entries"], 7)
        self.assertEqual(out["deduplicated"], 1)
        self.assertEqual(out["superseded"], 1)
        self.assertEqual(out["after_entries"], 5)
        text = self.mem().read_text()
        self.assertIn("Always verify tests. _(source: t1)_", text)
        latest_rule = [ln for ln in text.splitlines()
                       if ln.startswith("- [2026") and "Always verify" in ln]
        self.assertEqual(len(latest_rule), 1)
        self.assertTrue(latest_rule[0].startswith("- [2026-01-02"))
        self.assertIn("free-form note", text)

    def test_supersede_keeps_newest_decision(self) -> None:
        self.write_mem(self.SAMPLE)
        run_pm(self.root, "compact-memory")
        text = self.mem().read_text()
        self.assertIn("use plan B", text)
        self.assertNotIn("use plan A", text)

    def test_preserves_sections_outside_decisions(self) -> None:
        self.write_mem(self.SAMPLE)
        run_pm(self.root, "compact-memory")
        text = self.mem().read_text()
        self.assertIn("# Project Memory — demo", text)
        self.assertIn("## Standing Instructions", text)
        self.assertIn("- Keep secrets out.", text)
        self.assertIn("## Later Section", text)
        self.assertIn("- Preserve me verbatim.", text)
        # Section order preserved: Later Section stays after Decisions.
        self.assertLess(
            text.index("## Decisions & Lessons"), text.index("## Later Section")
        )

    def test_groups_entries_in_canonical_order(self) -> None:
        self.write_mem(self.SAMPLE)
        run_pm(self.root, "compact-memory")
        text = self.mem().read_text()
        section = text.split("## Decisions & Lessons", 1)[1].split("## Later Section", 1)[0]
        cats = []
        for ln in section.splitlines():
            if ln.startswith("- [") and "**" in ln:
                cats.append(ln.split("**")[1])
        self.assertEqual(cats, ["rule", "verify", "path", "decision", "lesson"])

    def test_archive_created_before_write(self) -> None:
        self.write_mem(self.SAMPLE)
        out = json_out(run_pm(self.root, "compact-memory"))
        archive = Path(out["archived_to"])
        self.assertTrue(archive.is_file())
        self.assertEqual(archive.read_text(), self.SAMPLE)
        self.assertIn(".pm/archive/MEMORY-", out["archived_to"])

    def test_dry_run_writes_nothing(self) -> None:
        self.write_mem(self.SAMPLE)
        out = json_out(run_pm(self.root, "compact-memory", "--dry-run"))
        self.assertTrue(out["changed"])
        self.assertIsNone(out["archived_to"])
        self.assertEqual(self.mem().read_text(), self.SAMPLE)
        self.assertFalse((self.root / ".pm" / "archive").exists())

    def test_idempotent_second_run(self) -> None:
        self.write_mem(self.SAMPLE)
        run_pm(self.root, "compact-memory")
        first = self.mem().read_text()
        out = json_out(run_pm(self.root, "compact-memory"))
        self.assertFalse(out["changed"])
        self.assertEqual(out["deduplicated"], 0)
        self.assertEqual(out["superseded"], 0)
        self.assertEqual(self.mem().read_text(), first)

    def test_keep_decisions_per_task_two(self) -> None:
        self.write_mem(self.SAMPLE)
        out = json_out(run_pm(self.root, "compact-memory", "--keep-decisions-per-task", "2"))
        self.assertEqual(out["superseded"], 0)
        text = self.mem().read_text()
        self.assertIn("use plan A", text)
        self.assertIn("use plan B", text)

    def test_no_memory_file_errors(self) -> None:
        self.mem().unlink()
        proc = run_pm(self.root, "compact-memory")
        self.assertNotEqual(proc.returncode, 0)


class ScheduleTests(ProjectTestCase):
    def test_add_list_remove_cycle(self) -> None:
        proc = run_pm(self.root, "schedule", "add", "nightly",
                      "Nightly toy patrol", "--spec", "check toys",
                      "--thread-id", "sched-1")
        self.assertEqual(proc.returncode, 0)
        out = json_out(run_pm(self.root, "schedule", "list"))
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["id"], "nightly")
        self.assertEqual(out[0]["title"], "Nightly toy patrol")
        self.assertEqual(out[0]["spec"], "check toys")
        self.assertEqual(out[0]["thread_id"], "sched-1")
        proc = run_pm(self.root, "schedule", "remove", "nightly")
        self.assertEqual(proc.returncode, 0)
        out = json_out(run_pm(self.root, "schedule", "list"))
        self.assertEqual(out, [])

    def test_add_duplicate_and_remove_missing_fail(self) -> None:
        run_pm(self.root, "schedule", "add", "s1", "One")
        self.assertNotEqual(run_pm(self.root, "schedule", "add", "s1", "Again").returncode, 0)
        self.assertNotEqual(run_pm(self.root, "schedule", "remove", "zz").returncode, 0)

    def test_empty_list_outputs_empty_array(self) -> None:
        self.assertEqual(json_out(run_pm(self.root, "schedule", "list")), [])

    def test_rendered_in_board_and_handoff(self) -> None:
        run_pm(self.root, "schedule", "add", "s1", "Patrol", "--spec", "spec text")
        board = (self.pm_dir() / "BOARD.md").read_text()
        self.assertIn("**Active Schedules**", board)
        self.assertIn("`s1`", board)
        ho = (self.pm_dir() / "HANDOFF.md").read_text()
        self.assertIn("## Active Schedules", ho)
        self.assertIn("spec text", ho)

    def test_absent_from_renders_when_empty(self) -> None:
        board = (self.pm_dir() / "BOARD.md").read_text()
        self.assertNotIn("Active Schedules", board)
        ho = (self.pm_dir() / "HANDOFF.md").read_text()
        self.assertNotIn("## Active Schedules", ho)

    def test_included_in_takeover_and_status(self) -> None:
        run_pm(self.root, "schedule", "add", "s1", "Patrol")
        out = json_out(run_pm(self.root, "takeover", "--thread-id", "t-9"))
        self.assertEqual(out["active_schedules"][0]["id"], "s1")
        out = json_out(run_pm(self.root, "status"))
        self.assertEqual(out["active_schedules"][0]["id"], "s1")


class PatrolTests(ProjectTestCase):
    def test_keys_and_healthy_project(self) -> None:
        out = json_out(run_pm(self.root, "patrol"))
        for key in ("active_workers", "overdue_tasks", "waiting_on_you", "blocked",
                    "sync_check", "memory_health", "schedules", "recommended_actions"):
            self.assertIn(key, out)
        self.assertEqual(out["active_workers"], [])
        self.assertIn("healthy", " ".join(out["recommended_actions"]))

    def test_stale_worker_flagged(self) -> None:
        run_pm(self.root, "add", "t1", "One")
        run_pm(self.root, "update", "t1", "--status", "running",
               "--worker-thread", "w-1")
        old = "2020-01-01T00:00:00+08:00"
        self.write_state(lambda d: d["tasks"][0].__setitem__("updated_at", old))
        out = json_out(run_pm(self.root, "patrol", "--stale-minutes", "10"))
        w = out["active_workers"][0]
        self.assertTrue(w["is_stale"])
        self.assertGreater(w["age_minutes"], 100000)
        self.assertTrue(any("t1" in a for a in out["recommended_actions"]))

    def test_fresh_worker_not_stale(self) -> None:
        run_pm(self.root, "add", "t1", "One")
        run_pm(self.root, "update", "t1", "--status", "running",
               "--worker-thread", "w-1", "--worker-link", "[w](x)")
        out = json_out(run_pm(self.root, "patrol"))
        self.assertFalse(out["active_workers"][0]["is_stale"])

    def test_overdue_task(self) -> None:
        run_pm(self.root, "add", "t1", "One", "--due", "2020-01-01T00:00:00+08:00")
        out = json_out(run_pm(self.root, "patrol"))
        self.assertEqual(out["overdue_tasks"][0]["id"], "t1")

    def test_waiting_and_blocked_listed(self) -> None:
        run_pm(self.root, "add", "a", "A")
        run_pm(self.root, "add", "b", "B")
        run_pm(self.root, "update", "a", "--status", "waiting_on_you", "--blocker", "q?")
        run_pm(self.root, "update", "b", "--status", "blocked", "--blocker", "dep")
        out = json_out(run_pm(self.root, "patrol"))
        self.assertEqual(out["waiting_on_you"][0]["id"], "a")
        self.assertEqual(out["blocked"][0]["id"], "b")

    def test_refresh_fixes_stale_board(self) -> None:
        time.sleep(0.02)
        self.touch(".pm/BOARD.md", time.time() - 60)
        out = json_out(run_pm(self.root, "patrol"))
        self.assertIn("board_stale", out["sync_check"]["warnings"])
        out = json_out(run_pm(self.root, "patrol", "--refresh"))
        self.assertIn("board_stale", out["sync_check"]["fixed"])
        self.assertIn("board_stale", out["sync_check"]["warnings"])

    def test_memory_health_reports(self) -> None:
        run_pm(self.root, "remember", "rule", "rule one")
        run_pm(self.root, "remember", "rule", "rule one")
        out = json_out(run_pm(self.root, "patrol"))
        mh = out["memory_health"]
        self.assertEqual(mh["duplicate_count"], 1)
        self.assertEqual(mh["entry_count"], 2)
        self.assertTrue(mh["needs_compaction"])


class InstallHooksTests(ProjectTestCase):
    def test_project_scope_installs_both_configs(self) -> None:
        out = json_out(run_pm(self.root, "install-hooks"))
        self.assertEqual(out["scope"], "project")
        self.assertEqual(len(out["updated"]), 2)
        self.assertTrue(out["hook_script"].endswith("pm_hook.py"))
        settings = json.loads((self.root / ".claude" / "settings.local.json").read_text())
        stop = settings["hooks"]["Stop"]
        self.assertEqual(len(stop), 1)
        self.assertNotIn("key", stop[0]["hooks"][0])
        self.assertIn("pm_hook.py", stop[0]["hooks"][0]["command"])
        agent = json.loads((self.root / ".agents" / "hooks.json").read_text())
        self.assertIn("Stop", agent["pm-state-sync"])
        self.assertIn("pm_hook.py", agent["pm-state-sync"]["Stop"][0]["command"])

    def test_project_scope_prefers_agent_dir(self) -> None:
        (self.root / ".agent").mkdir()
        out = json_out(run_pm(self.root, "install-hooks"))
        agent = json.loads((self.root / ".agent" / "hooks.json").read_text())
        self.assertIn("Stop", agent["pm-state-sync"])
        self.assertFalse((self.root / ".agents" / "hooks.json").exists())
        agent_path = (self.root / ".agent" / "hooks.json").resolve()
        self.assertTrue(any(Path(p).resolve() == agent_path for p in out["updated"]))

    def test_preserves_existing_settings(self) -> None:
        cfg = self.root / ".claude" / "settings.local.json"
        cfg.parent.mkdir(parents=True)
        cfg.write_text(json.dumps({
            "permissions": {"allow": ["Bash(ls*)"]},
            "hooks": {"Stop": [{"matcher": "", "hooks": [
                {"type": "command", "command": "echo other"}]}]},
        }))
        run_pm(self.root, "install-hooks")
        data = json.loads(cfg.read_text())
        self.assertEqual(data["permissions"], {"allow": ["Bash(ls*)"]})
        stop = data["hooks"]["Stop"]
        self.assertEqual(len(stop), 2)
        others = [e for e in stop if not any(
            "pm_hook.py" in h.get("command", "") for h in e["hooks"])]
        self.assertEqual(others[0]["hooks"][0]["command"], "echo other")

    def test_install_is_idempotent(self) -> None:
        first = json_out(run_pm(self.root, "install-hooks"))
        self.assertEqual(len(first["updated"]), 2)
        second = json_out(run_pm(self.root, "install-hooks"))
        self.assertEqual(second["updated"], [])
        settings = json.loads((self.root / ".claude" / "settings.local.json").read_text())
        self.assertEqual(len(settings["hooks"]["Stop"]), 1)

    def test_uninstall_removes_cleanly(self) -> None:
        run_pm(self.root, "install-hooks")
        out = json_out(run_pm(self.root, "install-hooks", "--uninstall"))
        self.assertEqual(len(out["updated"]), 2)
        settings = json.loads((self.root / ".claude" / "settings.local.json").read_text())
        self.assertNotIn("Stop", settings.get("hooks", {}))
        agent = json.loads((self.root / ".agents" / "hooks.json").read_text())
        self.assertNotIn("pm-state-sync", agent)

    def test_user_scope_uses_home_env(self) -> None:
        home = Path(tempfile.mkdtemp(prefix="pm-home-"))
        self.addCleanup(shutil.rmtree, home, True)
        out = json_out(run_pm(self.root, "install-hooks", "--user",
                              env={"HOME": str(home)}))
        self.assertEqual(out["scope"], "user")
        settings = json.loads((home / ".claude" / "settings.json").read_text())
        self.assertIn("pm_hook.py", settings["hooks"]["Stop"][0]["hooks"][0]["command"])
        agent = json.loads((home / ".gemini" / "config" / "hooks.json").read_text())
        self.assertIn("Stop", agent["pm-state-sync"])


class LifecycleRegressionTests(ProjectTestCase):
    def cli(self, *args, env=None):
        proc = run_pm(self.root, *args, env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout

    def test_worker_history_and_settlement(self):
        self.cli("add", "a", "A")
        self.cli("update", "a", "--worker-thread", "old", "--worker-kind", "delegate",
                 "--delegate-task-id", "d1", "--worker-link", "link", "--worker-status", "failed")
        self.cli("update", "a", "--settled")
        self.cli("update", "a", "--worker-thread", "new", "--delegate-task-id", "d2")
        task = self.state()["tasks"][0]
        old, = task["worker_attempts"]
        self.assertEqual(old["worker_thread_id"], "old")
        self.assertEqual(old["worker_kind"], "delegate")
        self.assertEqual(old["worker_status"], "failed")
        self.assertEqual(old["worker_link"], "link")
        self.assertEqual(old["delegate_task_id"], "d1")
        self.assertTrue(old["settled_at"].endswith("+08:00"))
        self.assertFalse(task.get("settled_at"))
        self.assertFalse(task.get("worker_link"))
        self.cli("update", "a", "--delegate-task-id", "d3")
        self.cli("update", "a", "--settled-at", "2026-01-01T10:00:00+08:00")
        pending, = json.loads(self.cli("patrol"))["unsettled_workers"]
        self.assertEqual(pending["delegate_task_id"], "d2")
        self.assertFalse(pending["current"])
        self.assertEqual(pending["prior_attempt"], 2)
        self.cli("update", "a", "--prior-attempt", "2", "--settled")
        self.assertEqual(json.loads(self.cli("patrol"))["unsettled_workers"], [])
        task = self.state()["tasks"][0]
        self.assertEqual(len(task["worker_attempts"]), 2)
        self.assertEqual(task["settled_at"], "2026-01-01T10:00:00+08:00")
        self.assertEqual(task["delegate_task_id"], "d3")
        self.assertNotEqual(run_pm(self.root, "update", "a", "--prior-attempt", "0", "--settled").returncode, 0)

    def test_board_limit_and_archived_dependencies(self):
        tasks = [{"id": str(i), "title": f"Item-{i:02}", "status": "done",
                  "updated_at": f"2020-01-{i:02}"} for i in range(1, 13)]
        self.write_state(lambda state: state.update(tasks=tasks))
        self.cli("add", "next", "Next", "--after", "1")
        board = (self.pm_dir() / "BOARD.md").read_text()
        self.assertIn("2 older done tasks", board)
        self.assertNotIn("Item-02", board)
        self.assertLess(board.index("Item-12"), board.index("Item-03"))
        before = self.state()
        preview = json.loads(self.cli("archive-tasks", "--before", "30d", "--dry-run"))
        self.assertEqual(len(preview["ids"]), 12)
        self.assertEqual(self.state(), before)
        self.assertFalse((self.pm_dir() / "archive").exists())
        result = json.loads(self.cli("archive-tasks", "--before", "2020-01-03"))
        self.assertEqual(json.loads(Path(result["archive"]).read_text()), tasks[:2])
        self.assertEqual(self.state()["archived_done_ids"], ["1", "2"])
        self.assertTrue(json.loads(self.cli("show", "1"))["archived"])
        self.cli("update", "next", "--status", "running")
        self.cli("add", "later", "Later", "--after", "2")
        for args in (("add", "1", "Again"), ("update", "2", "--status", "todo"),
                     ("decide", "1", "reopen")):
            self.assertNotEqual(run_pm(self.root, *args).returncode, 0)

    def test_takeover_and_worker_immunity(self):
        self.cli("takeover", "--thread-id", "old", "--link", "first", "--session-id", "retired")
        self.cli("takeover", "--thread-id", "old")
        self.assertEqual(self.state()["manager"]["link"], "first")
        self.cli("takeover", "--thread-id", "new", env={"CLAUDE_SESSION_ID": "active"})
        mgr = self.state()["manager"]
        self.assertEqual(mgr["link"], "")
        self.assertEqual(mgr["active_session_id"], "active")
        tr = make_transcript(self.root, [assistant_text("Discuss pm.py takeover and pm.py update"),
                                         assistant_text("delegate_task")])
        paths = [self.pm_dir() / name for name in ("BOARD.md", "HANDOFF.md")]
        for path in paths:
            path.unlink()
        for session in ("worker", "old", "retired", ""):
            proc = run_hook({"cwd": str(self.root), "session_id": session, "transcript_path": tr})
            self.assertEqual(proc.stdout, "")
            self.assertFalse(any(path.exists() for path in paths))
        proc = run_hook({"cwd": str(self.root), "session_id": "active", "transcript_path": tr})
        self.assertEqual(json_out(proc)["decision"], "block")
        self.assertTrue(all(path.exists() for path in paths))
        self.cli("takeover", "--thread-id", "third")
        self.assertFalse(self.state()["manager"]["active_session_id"])

    def test_read_only_commands_with_session(self):
        def snapshot():
            return {p.name: (p.read_bytes(), p.stat().st_mtime_ns)
                    for p in self.pm_dir().iterdir() if p.is_file()}
        before = snapshot()
        for args in (("schedule", "list"), ("compact-memory", "--dry-run"),
                     ("archive-tasks", "--before", "30", "--dry-run")):
            self.cli(*args, env={"CLAUDE_SESSION_ID": "reader"})
            self.assertEqual(snapshot(), before)

    def test_identical_decisions_keep_both_tasks(self):
        for task in ("one", "two"):
            self.cli("add", task, task)
            self.cli("decide", task, "Ship")
        self.cli("compact-memory")
        memory = (self.pm_dir() / "MEMORY.md").read_text()
        for task in ("one", "two"):
            self.assertIn(f"**decision** (`{task}`): Ship", memory)

    def test_sibling_handlers_survive(self):
        self.cli("install-hooks")
        claude = self.root / ".claude/settings.local.json"
        agent = self.root / ".agents/hooks.json"
        sibling = {"type": "command", "command": "python3 other_pm_hook.py"}
        data = json.loads(claude.read_text())
        entry = data["hooks"]["Stop"][0]
        entry["matcher"] = "keep"
        entry["hooks"].append(sibling)
        claude.write_text(json.dumps(data))
        data = json.loads(agent.read_text())
        data["pm-state-sync"]["Stop"].append(sibling)
        agent.write_text(json.dumps(data))
        for action in ("install-hooks", "uninstall-hooks"):
            self.cli(action)
            stop = json.loads(claude.read_text())["hooks"]["Stop"]
            self.assertEqual(stop[0], {"matcher": "keep", "hooks": [sibling]})
            handlers = json.loads(agent.read_text())["pm-state-sync"]["Stop"]
            self.assertIn(sibling, handlers)
            self.assertEqual(len(handlers), len(stop))
            self.assertEqual(len(stop), 2 if action == "install-hooks" else 1)

    def test_naive_patrol_dates(self):
        self.cli("add", "a", "A", "--due", "2000-01-01")
        self.write_state(lambda s: s["tasks"][0].update(status="running", updated_at="2000-01-01T12:00"))
        patrol = json.loads(self.cli("patrol"))
        self.assertTrue(patrol["active_workers"][0]["is_stale"])
        self.assertEqual(patrol["overdue_tasks"][0]["id"], "a")

    def test_atomic_replacement(self):
        paths = [self.pm_dir() / name for name in ("tasks.json", "BOARD.md", "HANDOFF.md", "MEMORY.md")]
        self.cli("add", "a", "A")
        handles = [path.open() for path in paths]
        for handle in handles:
            self.addCleanup(handle.close)
        self.cli("decide", "a", "Ship")
        for handle, path in zip(handles, paths):
            self.assertNotEqual(os.fstat(handle.fileno()).st_ino, path.stat().st_ino)



if __name__ == "__main__":
    unittest.main()
