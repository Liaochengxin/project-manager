import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class InteractionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.cli = [sys.executable, str(Path(__file__).resolve().parents[1] / "board.py"),
                    "--db", str(Path(folder.name) / "test.db"), "--role"]
        for key in ("a", "b"):
            self.call("space", key, key)
            self.call("project", key, "engineering", key, "criteria")
            self.call("bind", key, key)
            self.call("milestone", key, key, "goal")
            self.call("add", key, "engineering", "goal", "criteria", "--milestone", key)
        self.call("focus", "a")

    def call(self, *args, role="personal", reject=False):
        result = subprocess.run([*self.cli, role, *args], text=True, capture_output=True)
        self.assertEqual(result.returncode, int(reject), result.stderr)
        if not reject:
            return json.loads(result.stdout)

    def test_restore(self):
        self.call("workspace", "a", "mac", "local")
        self.call("workspace", "a", "remote", "remote")
        self.call("focus", "missing", reject=True)
        self.assertEqual(len(self.call("context")["workspaces"]["items"]), 2)
        self.call("unfocus")
        self.call("context", reject=True)
        self.call("focus", "b")
        self.assertEqual(self.call("context")["workspaces"]["items"], [])
        self.call("bind", "b", "a", reject=True)

    def test_handoff(self):
        self.call("expert", "a", "analysis", "bad", "unknown", "report", reject=True)
        self.call("expert", "a", "analysis", "[expert](t3-thread://v2/env/thread)", "readonly", "report")
        self.assertEqual(self.call("handoff", "a")["items"][0]["access"], "readonly")
        self.assertEqual(self.call("lookup", "Analysis")["items"][0]["task"], "a")
        self.assertNotIn("report", str(self.call("context")))
        self.call("focus", "b")
        self.call("handoff", "a", reject=True)
        self.assertFalse(self.call("lookup", "analysis")["items"])

    def test_sync(self):
        self.call("propose", "b", "delay", "log", role="research", reject=True)
        self.call("propose", "b", "delay", "log", role="engineering")
        self.assertEqual(self.call("portfolio")["items"][1]["pending"], 1)
        self.assertNotIn("delay", str(self.call("context")))
        self.call("resolve", "1", "ok", "source", reject=True)
        self.call("focus", "b")
        self.assertEqual(self.call("change", "1")["source"], "log")
        self.call("resolve", "1", "ok", "source", role="engineering", reject=True)
        self.call("resolve", "1", "declined", "source")
        self.call("resolve", "1", "again", "source", reject=True)
        self.assertEqual(self.call("inbox")["items"], [])
        self.assertEqual(self.call("context")["latest"]["items"][0]["summary"], "declined")
        self.assertEqual(self.call("show", "b")["state"], "planned")

    def test_bounded(self):
        for key in "abcdefa":
            self.call("remember", "knowledge", key, "x"*500, "--project", "a", "--source", "log")
        view = self.call("context")["latest"]
        self.assertTrue(view["more"])
        self.assertEqual(len(view["items"][0]["summary"]), 240)
        self.assertEqual(len(self.call("context", "--page", "2")["latest"]["items"]), 1)
