import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PM = ROOT / "pm.py"
BUNDLED_PM = ROOT / "skills" / "project-manager" / "scripts" / "pm.py"


class TestPM(unittest.TestCase):
    def run_pm(self, project_dir: Path, *args: str, check: bool = True, script: Path = PM) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(script), "--root", str(project_dir), *args],
            capture_output=True,
            text=True,
            check=check,
        )

    def test_bundled_skill_script_works_standalone(self) -> None:
        self.assertTrue(BUNDLED_PM.exists())
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "standalone"
            proj.mkdir()
            res = self.run_pm(proj, "init", "Solo", script=BUNDLED_PM)
            out = json.loads(res.stdout)
            self.assertEqual(out["project"], "Solo")
            self.assertTrue((proj / ".pm" / "BOARD.md").exists())

    def test_init_takeover_and_git_exclude(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "demo_proj"
            (proj / ".git" / "info").mkdir(parents=True)

            res = self.run_pm(proj, "init", "HZA", "--goal", "Verify background model")
            out = json.loads(res.stdout)
            self.assertEqual(out["project"], "HZA")
            self.assertTrue(out["git_excluded"])
            self.assertIn(".pm/", (proj / ".git" / "info" / "exclude").read_text(encoding="utf-8"))
            self.assertTrue((proj / ".pm" / "BOARD.md").exists())
            self.assertTrue((proj / ".pm" / "MEMORY.md").exists())
            self.assertTrue((proj / ".pm" / "HANDOFF.md").exists())

            t1 = json.loads(self.run_pm(proj, "takeover", "--thread-id", "thr-1").stdout)
            self.assertEqual(t1["active_thread_id"], "thr-1")
            self.assertIsNone(t1["previous_thread_id"])
            self.assertEqual(t1["recommended_title"], "PM · HZA")

            t2 = json.loads(
                self.run_pm(
                    proj,
                    "takeover",
                    "--thread-id",
                    "thr-2",
                    "--link",
                    "[PM · HZA](t3-thread://v2/env/thr-2)",
                ).stdout
            )
            self.assertEqual(t2["active_thread_id"], "thr-2")
            self.assertEqual(t2["previous_thread_id"], "thr-1")

            handoff_text = (proj / ".pm" / "HANDOFF.md").read_text(encoding="utf-8")
            self.assertIn("thr-2", handoff_text)
            self.assertIn("thr-1", handoff_text)

    def test_task_lifecycle_dependencies_decisions_and_memory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "proj"
            proj.mkdir()
            self.run_pm(proj, "init", "Demo")

            self.run_pm(proj, "add", "t1", "Audit inputs", "--acceptance", "All paths verified")
            self.run_pm(proj, "add", "t2", "Run fit", "--after", "t1", "--acceptance", "pytest passes")

            # Cannot start t2 before t1 is done
            bad = self.run_pm(proj, "update", "t2", "--status", "running", check=False)
            self.assertNotEqual(bad.returncode, 0)
            self.assertIn("unmet dependencies", bad.stderr)

            # Start t1 with worker link, flag waiting_on_you, decide, then finish
            self.run_pm(
                proj,
                "update",
                "t1",
                "--status",
                "running",
                "--worker-thread",
                "w-1",
                "--worker-link",
                "[Audit worker](t3-thread://v2/env/w-1)",
            )
            self.run_pm(
                proj,
                "update",
                "t1",
                "--status",
                "waiting_on_you",
                "--blocker",
                "Confirm Run 3 sample path",
            )
            board = (proj / ".pm" / "BOARD.md").read_text(encoding="utf-8")
            self.assertIn("## Waiting on you (1)", board)
            self.assertIn("Confirm Run 3 sample path", board)

            self.run_pm(proj, "decide", "t1", "Use Method1 Run3 combined", "--next-status", "in_review")
            mem = (proj / ".pm" / "MEMORY.md").read_text(encoding="utf-8")
            self.assertIn("Use Method1 Run3 combined", mem)

            self.run_pm(proj, "update", "t1", "--status", "done", "--evidence", "Verified 22/22 tests")
            self.run_pm(proj, "update", "t2", "--status", "running", "--worker-thread", "w-2")

            self.run_pm(proj, "remember", "lesson", "Never rm -r symlink with trailing slash", "--source", "t1")
            self.run_pm(proj, "handoff", "--summary", "t1 done, t2 running", "--next", "Review t2")

            st = json.loads(self.run_pm(proj, "status").stdout)
            self.assertEqual(st["counts"]["done"], 1)
            self.assertEqual(st["counts"]["running"], 1)
            self.assertEqual(st["counts"]["waiting_on_you"], 0)

            board = (proj / ".pm" / "BOARD.md").read_text(encoding="utf-8")
            self.assertIn("## Running (1)", board)
            self.assertIn("## Done (1)", board)
            self.assertIn("Verified 22/22 tests", board)


if __name__ == "__main__":
    unittest.main()
