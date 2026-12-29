import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class BoardTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        board = Path(__file__).resolve().parents[1] / "board.py"
        self.cli = [sys.executable, str(board), "--db", str(Path(folder.name) / "board.sqlite3")]
        self.call("add", "draft", "engineering", "Write report", "Include test results")

    def call(self, *args):
        return json.loads(subprocess.check_output([*self.cli, *args], text=True))

    def assert_rejected(self, message, *args):
        result = subprocess.run([*self.cli, *args], capture_output=True, text=True)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertEqual(result.stderr.strip(), message)

    def test_blocked_checkpoint_and_deadline(self):
        self.call("block", "draft", "Waiting for logs")
        self.call("dates", "draft", "--check", "2000-01-01T08:00:00+08:00")
        self.assertEqual(self.call("list")[0]["alerts"], ["check due"])
        self.call("dates", "draft", "--due", "2000-01-02T08:00:00+08:00")
        record, = self.call("list")
        self.assertEqual(record["state"], "blocked")
        self.assertEqual(record["blocker"], "Waiting for logs")
        self.assertCountEqual(record["alerts"], ["check due", "deadline reached"])

    def test_dependency_waits_for_acceptance(self):
        self.call("add", "summary", "personal", "Summarize", "Cite report", "--after", "draft")
        self.assert_rejected("waiting for ['draft']", "start", "summary", "Before work")
        self.call("start", "draft", "Collect results")
        self.call("submit", "draft", "Report ready")
        self.assert_rejected("waiting for ['draft']", "start", "summary", "During review")
        self.call("accept", "draft", "Verified results")
        record = self.call("start", "summary", "Report accepted")
        self.assertEqual(record["waiting_for"], [])
        self.assertEqual(record["state"], "working")

    def test_duplicate_start_and_premature_accept_leave_record_unchanged(self):
        working = self.call("start", "draft", "Collect results")
        self.assert_rejected("cannot start draft from working", "start", "draft", "Duplicate")
        self.assert_rejected("cannot accept draft from working", "accept", "draft", "Too early")
        self.assertEqual(self.call("show", "draft"), working)

    def test_revision_and_acceptance_persist(self):
        steps = [
            ("start", "Collect results"),
            ("submit", "First draft"),
            ("return", "Missing logs"),
            ("start", "Attach logs"),
            ("submit", "Revised draft with logs"),
            ("accept", "Verified logs"),
        ]
        for action, note in steps:
            self.call(action, "draft", note)
        record = self.call("show", "draft")
        self.assertEqual(record["state"], "accepted")
        self.assertEqual([(e["action"], e["note"]) for e in record["history"][1:]], steps)
        self.assertEqual(self.call("list"), [])
