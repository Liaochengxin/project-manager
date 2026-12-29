from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

import board


class FrameworkTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "board.db"
        self.cli = [sys.executable, board.__file__, "--db", str(self.path)]

    def call(self, *args, role="personal", error=None):
        cmd = self.cli + (["--role", role] if role else []) + list(args)
        result = subprocess.run(cmd, capture_output=True, text=True)
        if error:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(error, result.stderr)
            return
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def plan(self):
        self.call("project", "p", "engineering", "tool", "works")
        self.call("milestone", "m", "p", "requirements")
        self.call("milestone", "n", "p", "implementation")
        self.call("add", "a", "research", "method", "cited", "--milestone", "m")
        self.call("add", "b", "engineering", "tool", "tested", "--milestone", "n", "--after", "a")

    def deliver(self, key, role):
        self.call("start", key, "started", role=role)
        self.call("submit", key, "evidence", role=role)
        return self.call("accept", key, "checked")

    def test_old_database_survives_migration(self):
        with sqlite3.connect(self.path) as db:
            db.executescript(board.SCHEMA)
            db.execute("INSERT INTO tasks VALUES ('old','personal','goal','criteria','working',NULL,NULL)")
            db.execute("INSERT INTO history VALUES ('old','2025-01-01T00:00:00Z','start','original')")
        before = self.path.read_bytes()
        self.call("watch", error="run list before watch")
        self.assertEqual(self.path.read_bytes(), before)
        self.call("list")
        self.assertEqual(self.call("watch"), [])
        self.plan()
        old = self.call("show", "old")
        self.assertIsNone(old["milestone"])
        self.assertEqual(old["history"][0]["note"], "original")
        self.assertIsNone(old["history"][0]["role"])
        self.call("submit", "old", "legacy", role=None)
        self.call("add", "new", "research", "x", "y", "--milestone", "m", "--after", "old",
                  error="same project")

    def test_delegation_and_signoff(self):
        self.plan()
        self.call("start", "a", "claim", role=None, error="requires --role")
        self.call("start", "a", "claim", role="engineering", error="requires --role")
        self.call("start", "b", "claim", role="engineering", error="waiting for")
        self.call("start", "a", "begin", role="research")
        self.call("submit", "a", "verified", role="research")
        self.call("accept", "a", "my own", role="research", error="requires --role")
        self.call("accept", "a", "checked")
        self.call("finish", "p", "a", "too early", error="every milestone")
        task = self.deliver("b", "engineering")
        self.assertEqual([e["role"] for e in task["history"]],
                         ["personal", "engineering", "engineering", "personal"])
        self.call("finish", "p", "a", "not lead", error="project lead")
        self.assertTrue(self.call("finish", "p", "b", "done")["closed"])
        self.call("add", "c", "personal", "x", "x", "--milestone", "m", error="closed")
        self.assertEqual(self.call("watch"), [])

    def test_reopen_diamond_and_reaccept(self):
        self.plan()
        self.call("add", "c", "research", "compare", "sources", "--milestone", "m", "--after", "a")
        self.call("add", "d", "engineering", "merge", "run", "--milestone", "n",
                  "--after", "b", "--after", "c")
        for key in "abcd":
            self.deliver(key, "research" if key in "ac" else "engineering")
        self.call("finish", "p", "d", "verified")
        self.call("reopen", "a", "wrong data", role="research", error="requires --role")
        self.assertEqual(self.call("reopen", "a", "wrong data")["affected"], list("abcd"))
        self.assertFalse(self.call("projects", "p")["closed"])
        self.assertEqual([t["state"] for t in self.call("list")], ["returned"] * 4)
        d = self.call("show", "d")
        self.assertEqual(sum(e["action"] == "invalidate" for e in d["history"]), 1)
        self.deliver("a", "research")
        self.call("start", "d", "early", role="engineering", error="waiting for")
        for key in "bcd":
            self.deliver(key, "research" if key == "c" else "engineering")
        self.assertTrue(self.call("finish", "p", "d", "rechecked")["closed"])

    def test_readonly_watch_and_deadlines(self):
        now = datetime.now(timezone.utc)
        due = (now + timedelta(hours=12)).isoformat()
        late = (now + timedelta(days=2)).isoformat()
        past = (now - timedelta(days=1)).isoformat()
        self.call("project", "p", "engineering", "x", "y", "--due", due)
        self.call("milestone", "m", "p", "first", "--due", late, error="parent deadline")
        self.call("milestone", "m", "p", "first", "--due", due)
        self.call("add", "a", "engineering", "x", "y", "--milestone", "m", "--check", past)
        self.call("dates", "a", "--due", late, error="parent deadline")
        self.call("block", "a", "missing data", role="engineering")
        before = self.path.read_bytes()
        alerts = {row["kind"]: row for row in self.call("watch")}
        self.assertEqual(before, self.path.read_bytes())
        self.assertIn("due soon", alerts["project"]["reasons"])
        self.assertIn("due soon", alerts["milestone"]["reasons"])
        self.assertEqual(alerts["task"]["blocker"], "missing data")
        self.assertIn("check due", alerts["task"]["reasons"])
        self.assertEqual(len(self.call("watch", "--hours", "0")), 1)

    def test_project_recall_across_sessions(self):
        self.plan()
        self.call("remember", "decision", "input", "A", "--source", "PA", "--project", "p")
        self.call("remember", "knowledge", "notes", "B", "--source", "doc",
                  "--project", "p", role="research")
        self.assertEqual([i["value"] for i in self.call("recall", "--project", "p",
                                                         role="engineering")], ["A", "B"])
        self.assertEqual(self.call("recall"), [])

    def test_revise_parent_checks_inherited_limits_and_records_authority(self):
        self.plan()
        self.call("dates", "a", "--due", "2030-01-02T09:00:00+08:00")
        self.call("revise", "project", "p", "2030-01-01T00:00:00Z", "invalid",
                  error="parent deadline")
        self.assertIsNone(self.call("projects", "p")["due"])
        self.assertEqual(self.call("recall", "--project", "p"), [])
        self.call("revise", "project", "p", "2030-02-01T00:00:00Z", "approved")
        self.call("revise", "milestone", "m", "2030-01-10T00:00:00Z", "updated")
        self.call("revise", "project", "p", "clear", "unauthorized",
                  role="research", error="requires --role")
        self.assertEqual([r["source"] for r in self.call("recall", "--project", "p")],
                         ["approved", "updated"])

    def test_final_delivery_cannot_omit_an_independent_task(self):
        self.plan()
        self.call("add", "c", "engineering", "extra", "tested", "--milestone", "n")
        self.deliver("a", "research")
        self.deliver("b", "engineering")
        self.deliver("c", "engineering")
        self.call("finish", "p", "b", "incomplete", error="must depend on all")
