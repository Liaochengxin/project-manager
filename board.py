"""Shared T3 task board. Each invocation is one SQLite transaction."""

import argparse
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import interaction
import memory
import projects
import supervision
from organization import ROLES, authorize, require

DATABASE = Path(__file__).resolve().parent / "shared" / "board.sqlite3"
TRANSITIONS = {
    "start": ({"planned", "blocked", "returned"}, "working"),
    "block": ({"planned", "working", "returned", "review"}, "blocked"),
    "submit": ({"working"}, "review"),
    "return": ({"review"}, "returned"),
    "accept": ({"review"}, "accepted"),
}
SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY, owner TEXT NOT NULL, goal TEXT NOT NULL,
    criteria TEXT NOT NULL, state TEXT NOT NULL, due TEXT, checkpoint TEXT
);
CREATE TABLE IF NOT EXISTS dependencies (
    task TEXT REFERENCES tasks, prerequisite TEXT REFERENCES tasks,
    PRIMARY KEY (task, prerequisite)
);
CREATE TABLE IF NOT EXISTS history (
    task TEXT REFERENCES tasks, at TEXT NOT NULL, action TEXT NOT NULL,
    note TEXT NOT NULL
);
"""


def nonempty(value):
    if not value.strip():
        raise argparse.ArgumentTypeError("value cannot be blank")
    return value.strip()


def timestamp(value):
    try:
        date = datetime.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("expected ISO date and time") from exc
    if date.utcoffset() is None:
        raise argparse.ArgumentTypeError("include a UTC offset, e.g. +08:00")
    return date.isoformat()


def date_edit(value):
    return None if value == "clear" else timestamp(value)


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DATABASE)
    parser.add_argument("--role", choices=ROLES)
    commands = parser.add_subparsers(dest="action", required=True)
    projects.register(commands, nonempty, timestamp)
    memory.register(commands, nonempty)
    commands.add_parser("watch").add_argument("--hours", type=int, default=24)
    listing = commands.add_parser("list")
    listing.add_argument("--all", action="store_true", help="include accepted work")
    for action in ("show", "add", "note", "dates", "reopen", *TRANSITIONS):
        cmd = commands.add_parser(action)
        cmd.add_argument("id", type=nonempty)
        if action == "add":
            cmd.add_argument("owner", choices=ROLES)
            cmd.add_argument("goal", type=nonempty)
            cmd.add_argument("criteria", type=nonempty)
            cmd.add_argument("--after", action="append", default=[], type=nonempty)
            cmd.add_argument("--milestone", type=nonempty)
            cmd.add_argument("--due", type=timestamp)
            cmd.add_argument("--check", type=timestamp)
        if action == "dates":
            cmd.add_argument("--due", type=date_edit, default=argparse.SUPPRESS)
            cmd.add_argument("--check", type=date_edit, default=argparse.SUPPRESS)
        if action in TRANSITIONS or action in ("note", "reopen"):
            cmd.add_argument("note", type=nonempty)
    interaction.register(commands, nonempty)
    return parser.parse_args()


def task(db, key):
    row = db.execute("""SELECT t.*,m.project FROM tasks t
                        LEFT JOIN milestones m ON m.id=t.milestone WHERE t.id=?""", (key,)).fetchone()
    if row is None:
        raise ValueError(f"unknown task {key}")
    return dict(row)


def describe(db, key, now, detailed=True):
    item = task(db, key)
    deps = db.execute(
        "SELECT id,state FROM dependencies JOIN tasks ON prerequisite=id WHERE task=?",
        (key,),
    )
    item["dependencies"] = dict(deps)
    item["waiting_for"] = [k for k, v in item["dependencies"].items() if v != "accepted"]
    item["alerts"] = []
    if item["state"] != "accepted":
        for field, alert in (("checkpoint", "check due"), ("due", "deadline reached")):
            if item[field] and datetime.fromisoformat(item[field]) <= now:
                item["alerts"].append(alert)
    entries = db.execute(
        "SELECT at,action,note,role FROM history WHERE task=? ORDER BY rowid", (key,)
    )
    history = [dict(row) for row in entries]
    if detailed:
        item["history"] = history
    else:
        item["last_update"] = history[-1]
        if item["state"] == "blocked":
            item["blocker"] = next(e["note"] for e in reversed(history) if e["action"] == "block")
    return item


def execute(db, args, now):
    action = args.action
    if action in interaction.FIELDS:
        return interaction.execute(db, args, now)
    if action in ("project", "milestone", "projects", "finish", "revise"):
        return projects.execute(db, args, now)
    if action in ("remember", "recall"):
        return memory.execute(db, args, now)
    if action in ("list", "watch"):
        rows = db.execute("SELECT id FROM tasks WHERE ? OR state!='accepted' ORDER BY rowid",
                          (action == "list" and args.all,))
        tasks = [describe(db, row["id"], now, False) for row in rows]
        return supervision.watch(db, tasks, now, args.hours) if action == "watch" else tasks
    key = args.id
    if action == "show":
        return describe(db, key, now)
    if action == "add":
        milestone = args.milestone
        authorize(args.role, action, args.owner, milestone is not None)
    else:
        current = task(db, key)
        milestone = current["milestone"]
        authorize(args.role, action, current["owner"], milestone is not None)
    if action == "reopen":
        require(args.role, "personal")
        if current["state"] != "accepted":
            raise ValueError("only accepted work can be reopened")
        return {"affected": supervision.reopen(db, key, args.note, now)}
    if action in ("add", "dates"):
        if action == "dates":
            if current["state"] == "accepted":
                raise ValueError("accepted task is closed")
            if not hasattr(args, "check") and not hasattr(args, "due"):
                raise ValueError("specify --check or --due, with a time or 'clear'")
            due = getattr(args, "due", current["due"])
            check = getattr(args, "check", current["checkpoint"])
        else:
            due, check = args.due, args.check
        if check and due and datetime.fromisoformat(check) > datetime.fromisoformat(due):
            raise ValueError("checkpoint is after deadline")
        project_id = None
        if milestone:
            parent, limit = projects.context(db, milestone)
            project_id = parent["id"]
            if parent["final_task"]:
                raise ValueError("project is closed")
            projects.check_limit(due, limit)
            projects.check_limit(check, limit)
        if action == "add":
            for prerequisite in args.after:
                if task(db, prerequisite)["project"] != project_id:
                    raise ValueError("dependency must belong to the same project")
            db.execute("""INSERT INTO tasks(id,owner,goal,criteria,state,due,checkpoint,milestone)
                          VALUES (?,?,?,?,'planned',?,?,?)""",
                       (key, args.owner, args.goal, args.criteria, due, check, milestone))
            db.executemany("INSERT INTO dependencies VALUES (?,?)",
                           [(key, dep) for dep in args.after])
        else:
            db.execute("UPDATE tasks SET due=?, checkpoint=? WHERE id=?",
                       (due, check, key))
        note = f"due={due}, checkpoint={check}"
    else:
        item = describe(db, key, now)
        note = args.note
        if action in TRANSITIONS:
            allowed, target = TRANSITIONS[action]
            if item["state"] not in allowed:
                raise ValueError(f"cannot {action} {key} from {item['state']}")
            if action == "start" and item["waiting_for"]:
                raise ValueError(f"waiting for {item['waiting_for']}")
            db.execute("UPDATE tasks SET state=? WHERE id=?", (target, key))
    db.execute("INSERT INTO history(task,at,action,note,role) VALUES (?,?,?,?,?)",
               (key, now.isoformat(), action, note, args.role))
    return describe(db, key, now)


def run(path, args):
    readonly = args.action == "watch"
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) if readonly else sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    try:
        with db:
            db.execute("PRAGMA foreign_keys=ON")
            if readonly:
                db.execute("BEGIN")
                if "milestone" not in {r["name"] for r in db.execute("PRAGMA table_info(tasks)")}:
                    raise ValueError("board requires initialization or migration: run list before watch")
            else:
                # Schema changes and the claim share one lock, even on concurrent first use.
                db.executescript("BEGIN IMMEDIATE;\n" + SCHEMA + projects.SCHEMA + memory.SCHEMA + interaction.SCHEMA)
                if "milestone" not in {r["name"] for r in db.execute("PRAGMA table_info(tasks)")}:
                    db.execute("ALTER TABLE tasks ADD COLUMN milestone TEXT REFERENCES milestones(id)")
                if "role" not in {r["name"] for r in db.execute("PRAGMA table_info(history)")}:
                    db.execute("ALTER TABLE history ADD COLUMN role TEXT")
            return execute(db, args, datetime.now(timezone.utc))
    finally:
        db.close()


if __name__ == "__main__":
    args = arguments()
    try:
        print(json.dumps(run(args.db, args), indent=2, ensure_ascii=False))
    except (sqlite3.Error, ValueError) as error:
        raise SystemExit(str(error))
