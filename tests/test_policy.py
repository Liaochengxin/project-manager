"""Integration checks for the PM role instructions delivered to projects."""

from test_pm import MOUNT_END, MOUNT_START, ProjectTestCase, run_pm


class MountPolicyTests(ProjectTestCase):
    def test_upgrade_existing_mount_preserves_ordinary_and_worker_roles(self):
        old = f"{MOUNT_START}\nRead project memory.\n{MOUNT_END}"
        files = [self.root / name for name in ("AGENTS.md", "CLAUDE.md")]
        for path in files:
            path.write_text(f"Local instructions\n{old}\nKeep this too.\n")

        for _ in range(2):
            result = run_pm(self.root, "mount")
            self.assertEqual(result.returncode, 0, result.stderr)
            for path in files:
                text = path.read_text()
                self.assertTrue(text.startswith(f"Local instructions\n{MOUNT_START}"))
                self.assertTrue(text.endswith(f"{MOUNT_END}\nKeep this too.\n"))
                self.assertEqual(text.count(MOUNT_START), 1)
                self.assertNotIn("Read project memory.", text)
                self.assertIn("Appointed PM only: delegate every implementation", text)
                self.assertIn("unless the user explicitly requests direct PM implementation", text)
                self.assertIn("Report unavailable delegation", text)
                self.assertIn("read-only in ordinary/worker threads", text)
                self.assertIn("report decisions, blockers and evidence to the PM", text)
                self.assertIn("Ordinary sessions retain their usual role", text)
        self.assertEqual(files[0].read_text(), files[1].read_text())
        self.assertFalse(self.state().get("manager", {}).get("thread_id"))
