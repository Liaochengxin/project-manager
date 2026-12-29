import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class CoordinationTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.cli = [sys.executable, str(Path(__file__).resolve().parents[1] / "board.py"),
                    "--db", str(Path(folder.name) / "tasks.sqlite3")]
        self.call("add", "one", "research", "Compare options", "Cite both sources",
                  "--due", "2027-01-01T17:00:00+08:00")

    def call(self, *args):
        return json.loads(subprocess.check_output(self.cli + list(args), text=True))

    def test_competing_starts(self):
        runners = [subprocess.Popen(self.cli + ["start", "one", name], text=True,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                   for name in ("first run", "second run")]
        results = [process.communicate(timeout=15) for process in runners]
        self.assertEqual(sorted(p.returncode for p in runners), [0, 1])
        self.assertIn("cannot start one from working", "".join(err for out, err in results))
        history = self.call("show", "one")["history"]
        self.assertEqual([event["action"] for event in history], ["add", "start"])

    def test_date_changes_preserve_other_fields(self):
        record = self.call("dates", "one", "--check", "2027-01-01T08:00:00+00:00")
        self.assertEqual(record["due"], "2027-01-01T17:00:00+08:00")
        for invalid in ("2027-01-01T09:01:00+00:00", "2027-01-01T08:00:00"):
            result = subprocess.run(self.cli + ["dates", "one", "--check", invalid],
                                    capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(record["history"], self.call("show", "one")["history"])
        self.assertIsNone(self.call("dates", "one", "--check", "clear")["checkpoint"])
