import argparse
from datetime import datetime
import json
import sqlite3
import unittest

import memory


def nonempty(value):
    if not value.strip():
        raise argparse.ArgumentTypeError("value cannot be blank")
    return value.strip()


class MemoryTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA foreign_keys=ON;
            CREATE TABLE projects(id TEXT PRIMARY KEY);
            INSERT INTO projects VALUES ('a'), ('b');
        """ + memory.SCHEMA)
        self.now = datetime.fromisoformat("2026-12-27T09:30:00+08:00")
        self.parser = argparse.ArgumentParser()
        self.parser.add_argument("--role")
        memory.register(self.parser.add_subparsers(dest="action", required=True), nonempty)

    def call(self, *args):
        result = memory.execute(self.db, self.parser.parse_args(args), self.now)
        return json.loads(json.dumps(result))

    def test_latest_and_history_by_project_kind_and_key(self):
        def write(kind, value, *scope, key="format"):
            return self.call("--role", "personal", "remember", kind, key, value,
                             "--source", "source " + value, *scope)

        first = write("preference", "text")
        other = write("knowledge", "csv", "--project", "b")
        old = write("knowledge", "tsv", "--project", "a")
        decision = write("decision", "xml", "--project", "a")
        second = write("preference", "markdown")
        separate = write("knowledge", "utf-8", "--project", "a", key="encoding")
        latest = write("knowledge", "json", "--project", "a")
        records = [first, other, old, decision, second, separate, latest]
        self.assertEqual([r["version"] for r in records], [1, 1, 1, 1, 2, 1, 2])
        self.assertIsNone(first["project"])
        self.assertEqual((latest["project"], latest["kind"], latest["key"], latest["value"]),
                         ("a", "knowledge", "format", "json"))
        self.assertEqual(old["source"], "source tsv")
        self.assertEqual(latest["source"], "source json")
        self.assertEqual(latest["at"], self.now.isoformat())
        self.assertEqual(self.call("recall"), [second])
        self.assertEqual(self.call("recall", "--history"), [first, second])
        self.assertEqual(self.call("recall", "--project", "a"),
                         [decision, second, separate, latest])
        self.assertEqual(self.call("recall", "--project", "b"), [other, second])
        self.assertEqual(self.call("recall", "--project", "a", "--history"),
                         [first, old, decision, second, separate, latest])

    def test_writer_permissions(self):
        for role in (None, "personal", "engineering", "research", "unknown"):
            for kind in ("preference", "decision", "knowledge"):
                with self.subTest(role=role, kind=kind):
                    args = ["--role", role] if role else []
                    args.extend(["remember", kind, "key", "value", "--source", "review"])
                    if kind != "preference":
                        args.extend(["--project", "a"])
                    if role == "personal" or (role in ("engineering", "research")
                                              and kind == "knowledge"):
                        self.assertEqual(self.call(*args)["role"], role)
                    else:
                        with self.assertRaises(ValueError):
                            self.call(*args)
        self.assertEqual(len(self.call("recall", "--project", "a", "--history")), 5)

    def test_invalid_scope_and_unknown_project(self):
        for kind, scope in (("preference", ["--project", "a"]), ("decision", []),
                            ("knowledge", []), ("knowledge", ["--project", "missing"])):
            with self.subTest(kind=kind, scope=scope), self.assertRaises(ValueError):
                self.call("--role", "personal", "remember", kind, "k", "v", "--source", "s", *scope)
        with self.assertRaises(ValueError):
            self.call("recall", "--project", "missing")
        self.assertEqual(self.call("recall", "--project", "a", "--history"), [])

    def test_blank_fields_rejected_by_execute(self):
        args = self.parser.parse_args(["--role", "personal", "remember", "preference",
                                       "k", "v", "--source", "s"])
        for field in ("key", "value", "source"):
            invalid = argparse.Namespace(**{**vars(args), field: "  "})
            with self.subTest(field=field), self.assertRaises(ValueError):
                memory.execute(self.db, invalid, self.now)

    def test_caller_can_roll_back(self):
        self.db.execute("BEGIN")
        self.call("--role", "personal", "remember", "preference", "k", "v", "--source", "s")
        self.assertEqual(len(self.call("recall")), 1)
        self.db.rollback()
        self.assertEqual(self.call("recall"), [])
