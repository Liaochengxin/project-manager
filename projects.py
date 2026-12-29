"""Project and milestone ownership, delivery and rollups."""

from datetime import datetime

import memory
from organization import ROLES, require

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY, lead TEXT NOT NULL, goal TEXT NOT NULL, criteria TEXT NOT NULL,
    priority INTEGER NOT NULL, due TEXT, final_task TEXT REFERENCES tasks(id)
);
CREATE TABLE IF NOT EXISTS milestones (
    id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES projects(id),
    goal TEXT NOT NULL, due TEXT
);
"""


def register(commands, nonempty, timestamp):
    project = commands.add_parser("project", help="create a project with one delivery lead")
    project.add_argument("id", type=nonempty)
    project.add_argument("lead", choices=ROLES)
    project.add_argument("goal", type=nonempty)
    project.add_argument("criteria", type=nonempty)
    project.add_argument("--priority", type=int, choices=(1, 2, 3), default=2)
    project.add_argument("--due", type=timestamp)
    milestone = commands.add_parser("milestone")
    milestone.add_argument("id", type=nonempty)
    milestone.add_argument("project", type=nonempty)
    milestone.add_argument("goal", type=nonempty)
    milestone.add_argument("--due", type=timestamp)
    commands.add_parser("projects").add_argument("id", nargs="?", type=nonempty)
    finish = commands.add_parser("finish", help="sign off on the lead's accepted delivery")
    finish.add_argument("id", type=nonempty)
    finish.add_argument("task", type=nonempty)
    finish.add_argument("note", type=nonempty)
    revise = commands.add_parser("revise", help="change an authorized project or milestone deadline")
    revise.add_argument("scope", choices=("project", "milestone"))
    revise.add_argument("id", type=nonempty)
    revise.add_argument("due", type=lambda value: None if value == "clear" else timestamp(value))
    revise.add_argument("reason", type=nonempty)


def project(db, key):
    row = db.execute("SELECT * FROM projects WHERE id=?", (key,)).fetchone()
    if row is None:
        raise ValueError(f"unknown project {key}")
    return dict(row)


def check_limit(value, limit):
    if value and limit and datetime.fromisoformat(value) > datetime.fromisoformat(limit):
        raise ValueError("date exceeds parent deadline")


def context(db, milestone):
    row = db.execute("SELECT * FROM milestones WHERE id=?", (milestone,)).fetchone()
    if row is None:
        raise ValueError(f"unknown milestone {milestone}")
    parent = project(db, row["project"])
    return parent, row["due"] or parent["due"]


def overview(db, key):
    result = project(db, key)
    milestones = []
    for row in db.execute("SELECT * FROM milestones WHERE project=? ORDER BY rowid", (key,)):
        tasks = [dict(t) for t in db.execute(
            "SELECT id, owner, state FROM tasks WHERE milestone=? ORDER BY rowid", (row["id"],)
        )]
        done = sum(t["state"] == "accepted" for t in tasks)
        milestones.append(dict(row, tasks=tasks, accepted=done, complete=bool(tasks) and done == len(tasks)))
    result["milestones"] = milestones
    result["ready"] = bool(milestones) and all(m["complete"] for m in milestones)
    result["closed"] = result["final_task"] is not None
    return result


def portfolio(db):
    return [overview(db, row["id"]) for row in db.execute("SELECT id FROM projects ORDER BY priority,rowid")]


def revise(db, args, now):
    if args.scope == "project":
        parent = project(db, args.id)
        old = parent["due"]
        db.execute("UPDATE projects SET due=? WHERE id=?", (args.due, args.id))
        parent["due"] = args.due
    else:
        parent, _ = context(db, args.id)
        old = db.execute("SELECT due FROM milestones WHERE id=?", (args.id,)).fetchone()[0]
        db.execute("UPDATE milestones SET due=? WHERE id=?", (args.due, args.id))
    if parent["final_task"]:
        raise ValueError("project is closed")
    # Validate the entire hierarchy in this transaction, including inherited limits.
    for row in db.execute("""
        SELECT m.due AS milestone_due,t.due,t.checkpoint FROM milestones m
        LEFT JOIN tasks t ON t.milestone=m.id WHERE m.project=?
    """, (parent["id"],)):
        check_limit(row["milestone_due"], parent["due"])
        for field in ("due", "checkpoint"):
            check_limit(row[field], row["milestone_due"] or parent["due"])
    memory.record(db, now, parent["id"], "decision", f"{args.scope}:{args.id}:due",
                  f"{old} -> {args.due}", args.reason, args.role)
    return parent["id"]


def execute(db, args, now):
    if args.action == "projects":
        return overview(db, args.id) if args.id else portfolio(db)
    require(args.role, "personal")
    key = args.id
    if args.action == "project":
        db.execute("INSERT INTO projects(id,lead,goal,criteria,priority,due) VALUES (?,?,?,?,?,?)",
                   (key, args.lead, args.goal, args.criteria, args.priority, args.due))
    elif args.action == "milestone":
        parent = project(db, args.project)
        if parent["final_task"]:
            raise ValueError("project is closed")
        check_limit(args.due, parent["due"])
        db.execute("INSERT INTO milestones VALUES (?,?,?,?)",
                   (key, args.project, args.goal, args.due))
        key = args.project
    elif args.action == "revise":
        key = revise(db, args, now)
    elif args.action == "finish":
        state = overview(db, key)
        if state["closed"] or not state["ready"]:
            raise ValueError("requires an open project with every milestone accepted")
        if not any(t["id"] == args.task and t["owner"] == state["lead"]
                   for m in state["milestones"] for t in m["tasks"]):
            raise ValueError("final delivery must belong to the project lead")
        covered = {row[0] for row in db.execute("""
            WITH RECURSIVE inputs(id) AS (
                SELECT ? UNION SELECT prerequisite FROM dependencies JOIN inputs ON task=inputs.id
            ) SELECT id FROM inputs
        """, (args.task,))}
        if any(t["id"] not in covered for m in state["milestones"] for t in m["tasks"]):
            raise ValueError("final delivery must depend on all other project tasks")
        db.execute("UPDATE projects SET final_task=? WHERE id=?", (args.task, key))
        db.execute("INSERT INTO history(task,at,action,note,role) VALUES (?,?,?,?,?)",
                   (args.task, now.isoformat(), "finish", args.note, args.role))
    else:
        raise ValueError("unknown project command")
    return overview(db, key)
