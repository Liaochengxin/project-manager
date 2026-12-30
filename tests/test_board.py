"""Task drill-down and task-scoped reply regression tests."""
import json

from test_pm import ProjectTestCase, run_pm


class BoardTest(ProjectTestCase):
    def cli(self, *args):
        result = run_pm(self.root, *args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def board(self):
        return (self.pm_dir() / "BOARD.md").read_text()

    def test_task_lifecycle(self):
        url = "t3-thread://v2/env/thread:task%3A1"
        link = r"[Review \& fix](" + url + ")"
        self.cli("add", "fix", "Repair", "--acceptance", "Tests pass")
        self.cli("update", "fix", "--status", "running", "--worker-thread", "thread:task%3A1",
                 "--worker-link", link, "--step", "Diagnose", "--step", "Repair",
                 "--complete-step", "1", "--output", "[Diff](../../changes.patch)", "--output", "Build")
        self.assertIn(f"[Open worker]({url})", self.board())
        self.assertIn("[Details](tasks/fix.md)", self.board())
        self.assertIn("[Outputs (2)](tasks/fix.md#outputs)", self.board())
        self.assertIn("1/2 steps", self.board())
        self.cli("update", "fix", "--status", "waiting_on_you", "--blocker", "Which branch?")
        self.assertIn("Which branch?", self.board())
        self.assertIn(f"[Reply to worker]({url})", self.board())
        page = self.pm_dir() / "tasks/fix.md"
        for value in ("[Project board](../BOARD.md)", "Tests pass", "[x] 1. Diagnose", "[ ] 2. Repair",
                      "[Diff](../../changes.patch)", "Which branch?", f"[Reply to worker]({url})"):
            self.assertIn(value, page.read_text())
        self.cli("decide", "fix", "Use main", "--next-status", "running")
        self.assertNotIn("Which branch?", self.board())
        self.cli("update", "fix", "--status", "done", "--complete-step", "1", "--complete-step", "2",
                 "--settled", "--evidence", "Verified")
        self.assertIn("Decision: Use main", page.read_text())
        self.assertIn("Verified", page.read_text())
        self.assertIn("2/2 steps", self.board())
        self.assertIn(f"[View worker]({url})", self.board())
        self.assertEqual(self.state()["tasks"][0]["worker_link"], link)

    def test_reassignment_never_replies_to_previous_worker(self):
        self.cli("add", "one", "Title")
        self.cli("update", "one", "--status", "waiting_on_you", "--blocker", "Choose",
                 "--worker-thread", "old", "--worker-link", "t3-thread://v2/env/old", "--settled")
        self.assertNotIn("Reply to worker", self.board())
        self.cli("update", "one", "--worker-thread", "new")
        self.assertNotIn("env/old", self.board())
        self.assertIn("worker: `new`", self.board())

    def test_invalid_updates_do_not_persist(self):
        self.cli("add", "a", "Title")
        original = self.state()
        for flag, value in (("--complete-step", "0"), ("--complete-step", "2"),
                            ("--output", " "), ("--step", "")):
            result = run_pm(self.root, "update", "a", "--step", "First", flag, value)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(self.state(), original)

    def test_safe_names_and_directory(self):
        for key in ("../BOARD", "A", "a", "/abs/path"):
            self.cli("add", key, "Title")
        directory = self.pm_dir() / "tasks"
        self.assertEqual(len(list(directory.glob("*.md"))), 4)
        self.assertIn("Project Board", self.board())
        directory.rename(self.pm_dir() / "old")
        directory.symlink_to(self.root)
        self.assertNotEqual(run_pm(self.root, "render").returncode, 0)
        self.assertFalse((self.root / "a.md").exists())

    def test_sync_and_archive(self):
        self.cli("add", "a", "Title")
        self.cli("update", "a", "--status", "done", "--output", "Report")
        page = self.pm_dir() / "tasks/a.md"
        other = page.with_name("other.md")
        other.write_text("Unrelated")
        page.unlink()
        self.assertIn("task_page_stale:a", json.loads(self.cli("check-sync"))["warnings"])
        self.assertFalse(page.exists())
        self.assertIn("task_page_stale:a", json.loads(self.cli("check-sync", "--fix"))["fixed"])
        self.assertIn("Report", page.read_text())
        self.assertTrue(json.loads(self.cli("check-sync"))["ok"])
        self.cli("archive-tasks", "--before", "2100-01-01", "--dry-run")
        self.assertTrue(page.exists())
        self.cli("archive-tasks", "--before", "2100-01-01")
        self.assertFalse(page.exists())
        self.assertEqual(other.read_text(), "Unrelated")
        self.assertNotIn("tasks/a.md", self.board())

    def test_task_page_collision_does_not_mutate_state(self):
        path = self.pm_dir() / "tasks/a.md"
        path.parent.mkdir(exist_ok=True)
        path.write_text("Personal notes")
        before = self.state()
        result = run_pm(self.root, "add", "a", "Title")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("non-generated", result.stderr)
        self.assertEqual(before, self.state())
        self.assertEqual(path.read_text(), "Personal notes")

    def test_upgrade_current_mtime(self):
        self.cli("add", "a", "Title")
        page = self.pm_dir() / "tasks/a.md"
        page.unlink()
        (self.pm_dir() / "BOARD.md").write_text("# Legacy board")
        out = json.loads(self.cli("check-sync", "--fix"))
        self.assertIn("board_stale", out["fixed"])
        self.assertIn("[Details](tasks/a.md)", self.board())
        self.assertTrue(page.exists())
