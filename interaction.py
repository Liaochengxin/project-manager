"""Persistent project focus, bounded views and explicit specialist handoffs."""
import re

import memory
from organization import require

SCHEMA = """
CREATE TABLE IF NOT EXISTS spaces(id TEXT PRIMARY KEY, goal TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS bindings(
 project TEXT PRIMARY KEY REFERENCES projects, space TEXT NOT NULL REFERENCES spaces);
CREATE TABLE IF NOT EXISTS workspaces(
 space TEXT REFERENCES spaces, environment TEXT, workspace TEXT,
 PRIMARY KEY(space,environment,workspace));
CREATE TABLE IF NOT EXISTS focus(slot INTEGER PRIMARY KEY CHECK(slot=1), space TEXT REFERENCES spaces);
CREATE TABLE IF NOT EXISTS experts(
 task TEXT REFERENCES tasks, topic TEXT, link TEXT, access TEXT, evidence TEXT, checked TEXT,
 PRIMARY KEY(task,topic));
CREATE TABLE IF NOT EXISTS changes(
 id INTEGER PRIMARY KEY, task TEXT REFERENCES tasks, impact TEXT, source TEXT,
 author TEXT, at TEXT, resolution INTEGER REFERENCES memories);
"""

FIELDS = {
    "space": "space goal", "bind": "space project", "workspace": "space environment workspace",
    "focus": "space", "unfocus": "", "portfolio": "", "context": "",
    "expert": "task topic link access evidence", "handoff": "task", "lookup": "query",
    "change": "change", "propose": "task impact source", "inbox": "", "resolve": "change decision source",
}


def register(commands, nonempty):
    for name, fields in FIELDS.items():
        cmd = commands.add_parser(name)
        for field in fields.split():
            if field == "access":
                cmd.add_argument(field, choices=("interactive", "readonly", "unknown"))
            else:
                cmd.add_argument(field, type=nonempty)
        if name in ("context", "portfolio", "inbox", "handoff", "lookup"):
            cmd.add_argument("--page", type=int, default=1)


def page(db, args, query, params=()):
    if args.page < 1:
        raise ValueError("page must be positive")
    rows = db.execute(query + " LIMIT 6 OFFSET ?", (*params, (args.page - 1) * 5)).fetchall()
    return {"items": [dict(row) for row in rows[:5]], "more": len(rows) > 5}


def active(db):
    row = db.execute("SELECT space FROM focus").fetchone()
    if not row:
        raise ValueError("choose a project with focus first")
    return row[0]


TASKS = """ FROM tasks t JOIN milestones m ON m.id=t.milestone
            JOIN bindings b ON b.project=m.project """


def execute(db, args, now):
    action = args.action
    if action != "propose":
        require(args.role, "personal")
    if action == "space":
        db.execute("INSERT INTO spaces VALUES(?,?)", (args.space, args.goal))
    elif action == "bind":
        db.execute("INSERT INTO bindings VALUES(?,?)", (args.project, args.space))
    elif action == "workspace":
        db.execute("INSERT INTO workspaces VALUES(?,?,?)", (args.space, args.environment, args.workspace))
    elif action == "focus":
        db.execute("INSERT INTO focus VALUES(1,?) ON CONFLICT(slot) DO UPDATE SET space=excluded.space",
                   (args.space,))
    elif action == "unfocus":
        db.execute("DELETE FROM focus")
    elif action == "portfolio":
        return page(db, args, """
            SELECT s.id,substr(s.goal,1,160) goal, f.space IS NOT NULL focused,
              (SELECT count(*) FROM bindings b JOIN projects p ON p.id=b.project
               WHERE b.space=s.id AND p.final_task IS NULL) open_plans,
              (SELECT count(*) FROM changes c JOIN tasks t ON c.task=t.id
               JOIN milestones m ON t.milestone=m.id JOIN bindings b ON m.project=b.project
               WHERE b.space=s.id AND c.resolution IS NULL) pending
            FROM spaces s LEFT JOIN focus f ON f.space=s.id ORDER BY s.id""")
    elif action in ("context", "inbox"):
        space = active(db)
        pending = page(db, args, """SELECT c.id,c.task,substr(c.impact,1,240) impact,c.author,c.at"""
                       + TASKS + """ JOIN changes c ON c.task=t.id
                       WHERE b.space=? AND resolution IS NULL ORDER BY c.id""", (space,))
        if action == "inbox":
            return pending
        return {
            "space": space, "pending": pending,
            "goal": db.execute("SELECT substr(goal,1,240) FROM spaces WHERE id=?", (space,)).fetchone()[0],
            "workspaces": page(db, args, """SELECT environment,workspace FROM workspaces
                WHERE space=? ORDER BY environment,workspace""", (space,)),
            "plans": page(db, args, """SELECT p.id,substr(p.goal,1,160) goal,p.due,p.final_task
                FROM projects p JOIN bindings b ON b.project=p.id WHERE b.space=?
                ORDER BY p.final_task IS NULL DESC,p.priority,p.rowid DESC""", (space,)),
            "open_tasks": page(db, args, """SELECT t.id,t.owner,t.state,t.due,t.checkpoint,
                substr(t.goal,1,160) goal""" + TASKS + """ WHERE b.space=? AND t.state!='accepted'
                ORDER BY t.state='blocked' DESC,t.rowid""", (space,)),
            "latest": page(db, args, """SELECT r.project,r.kind,r.key,substr(r.value,1,240) summary,r.at
                FROM memories r JOIN bindings b ON r.project=b.project WHERE b.space=?
                AND r.id IN (SELECT max(id) FROM memories GROUP BY project,kind,key)
                ORDER BY r.id DESC""", (space,)),
        }
    elif action == "lookup":
        return page(db, args, """SELECT e.task,e.topic,e.access,e.checked,t.owner""" + TASKS + """
            JOIN experts e ON e.task=t.id WHERE b.space=? AND
            (instr(lower(e.topic),lower(?)) OR instr(lower(t.goal),lower(?)))
            ORDER BY e.checked DESC,e.task,e.topic""", (active(db), args.query, args.query))
    elif action == "change":
        row = db.execute("SELECT c.*" + TASKS + """ JOIN changes c ON c.task=t.id
            WHERE b.space=? AND c.id=?""", (active(db), args.change)).fetchone()
        if not row:
            raise ValueError("no such change in focus")
        return dict(row)
    elif action == "resolve":
        row = db.execute("SELECT m.project,c.id" + TASKS + """ JOIN changes c ON c.task=t.id
            WHERE b.space=? AND c.id=? AND resolution IS NULL""", (active(db), args.change)).fetchone()
        if not row:
            raise ValueError("no such pending change in focus")
        decision = memory.record(db, now, row["project"], "decision", f"change-{row['id']}",
                                 args.decision, args.source, args.role)
        db.execute("UPDATE changes SET resolution=? WHERE id=?", (decision["id"], row["id"]))
        return decision
    else:
        task = db.execute("SELECT t.owner,b.space" + TASKS + " WHERE t.id=?", (args.task,)).fetchone()
        if not task:
            raise ValueError("task has no registered project")
        if action == "propose":
            require(args.role, "personal", task["owner"])
            cursor = db.execute("INSERT INTO changes(task,impact,source,author,at) VALUES(?,?,?,?,?)",
                                (args.task, args.impact, args.source, args.role, now.isoformat()))
            return {"pending": cursor.lastrowid}
        if task["space"] != active(db):
            raise ValueError("task outside focus")
        if action == "handoff":
            return page(db, args, """SELECT * FROM experts WHERE task=? ORDER BY topic""", (args.task,))
        if not re.fullmatch(r'\[[^\]\n]+\]\(t3-thread://v2/[^/\s)]+/[^\s)]+\)', args.link):
            raise ValueError("expected T3 thread link")
        db.execute("""INSERT INTO experts VALUES(?,?,?,?,?,?) ON CONFLICT(task,topic) DO UPDATE SET
            link=excluded.link,access=excluded.access,evidence=excluded.evidence,checked=excluded.checked""",
            (args.task, args.topic, args.link, args.access, args.evidence, now.isoformat()))
    return {"ok": action}
