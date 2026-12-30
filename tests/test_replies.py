"""Reconcile direct worker replies before prompting the user again."""

from test_pm import ProjectTestCase, json_out, run_pm


class WorkerReplyTests(ProjectTestCase):
    def cli(self, *args):
        result = run_pm(self.root, *args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def handoff_waiting(self):
        text = (self.pm_dir() / "HANDOFF.md").read_text()
        return text.split("## Waiting on You")[1].split("## Active Workers")[0]

    def test_only_current_unsettled_worker_in_decision_queue(self):
        self.cli("add", "a", "A")
        self.cli("update", "a", "--worker-thread", "old", "--worker-link", "[Old](t3-thread://v2/env/old)")
        link = "[Current](t3-thread://v2/env/current)"
        self.cli("update", "a", "--status", "waiting_on_you", "--blocker", "Which?",
                 "--worker-thread", "current", "--worker-link", link, "--delegate-task-id", "d",
                 "--worker-kind", "delegate", "--worker-status", "waiting")
        patrol = json_out(self.cli("patrol"))
        item, = patrol["waiting_on_you"]
        self.assertEqual(item["worker_thread_id"], "current")
        self.assertEqual(item["worker_link"], link)
        self.assertEqual(item["delegate_task_id"], "d")
        self.assertIn("t3_thread_read", patrol["recommended_actions"][0])
        self.assertIn(link, self.handoff_waiting())
        self.assertNotIn("[Old]", self.handoff_waiting())
        self.cli("update", "a", "--settled")
        patrol = json_out(self.cli("patrol"))
        self.assertNotIn("worker_link", patrol["waiting_on_you"][0])
        self.assertNotIn("t3_thread_read", " ".join(patrol["recommended_actions"]))
        self.assertNotIn(link, self.handoff_waiting())

    def test_native_worker_uses_native_reports(self):
        self.cli("add", "a", "A")
        self.cli("update", "a", "--status", "waiting_on_you", "--blocker", "Which?",
                 "--worker-thread", "/root/a", "--worker-kind", "native")
        patrol = json_out(self.cli("patrol"))
        self.assertEqual(patrol["waiting_on_you"][0]["worker_kind"], "native")
        for text in (self.handoff_waiting(), " ".join(patrol["recommended_actions"])):
            self.assertIn("native worker reports", text)
            self.assertNotIn("t3_thread_read", text)
        link = "[Native](t3-thread://v2/env/worker)"
        self.cli("update", "a", "--worker-link", link)
        self.assertIn(link, self.handoff_waiting())
        self.assertIn("t3_thread_read", self.handoff_waiting())
        self.assertIn("t3_thread_read", json_out(self.cli("patrol"))["recommended_actions"][0])

    def test_resume_requires_dependencies_and_preserves_decision_on_failure(self):
        self.cli("add", "a", "A")
        self.cli("add", "b", "B", "--after", "a")
        self.cli("update", "b", "--status", "waiting_on_you", "--blocker", "Which?",
                 "--worker-thread", "current")
        before = self.state()
        memory = self.pm_dir() / "MEMORY.md"
        original = memory.read_text()
        args = ("decide", "b", "Option B", "--next-status", "running")
        failed = run_pm(self.root, *args)
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("unmet dependencies: a", failed.stderr)
        self.assertEqual(before, self.state())
        self.assertEqual(original, memory.read_text())
        self.cli("update", "a", "--status", "done")
        self.cli(*args)
        task = json_out(self.cli("show", "b"))
        self.assertEqual(task["status"], "running")
        self.assertEqual(task["worker_thread_id"], "current")
        self.assertEqual(task["blocker"], "")
        self.assertEqual(memory.read_text().count("Option B"), 1)
        self.assertEqual(json_out(self.cli("patrol"))["waiting_on_you"], [])
