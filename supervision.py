"""Read-only risk report and transactional withdrawal of stale work."""

from datetime import datetime, timedelta

import projects


def watch(db, tasks, now, hours):
    if hours < 0:
        raise ValueError("hours must be nonnegative")
    horizon = now + timedelta(hours=hours)
    issues = []

    def report(kind, record, reasons, **extra):
        due = record["due"]
        if due:
            when = datetime.fromisoformat(due)
            if when <= now:
                reasons.append("deadline reached")
            elif when <= horizon:
                reasons.append("due soon")
        if reasons:
            issues.append(dict(kind=kind, id=record["id"], due=due, reasons=reasons, **extra))

    for p in projects.portfolio(db):
        if p["closed"]:
            continue
        reasons = []
        if not p["milestones"]:
            reasons.append("no milestones")
        if p["ready"]:
            reasons.append("awaiting project sign-off")
        report("project", p, reasons, lead=p["lead"])
        for m in p["milestones"]:
            if not m["complete"]:
                report("milestone", m, [] if m["tasks"] else ["no tasks"],
                       project=p["id"], lead=p["lead"])
    for task in tasks:
        if task["state"] == "accepted":
            continue
        reasons = []
        if task["state"] in {"review", "returned", "blocked"}:
            reasons.append(task["state"])
        if "check due" in task["alerts"]:
            reasons.append("check due")
        report("task", task, reasons, owner=task["owner"], project=task["project"],
               blocker=task.get("blocker"), checkpoint=task["checkpoint"],
               waiting_for=task["waiting_for"])
    return issues


def reopen(db, key, note, now):
    # An accepted result can have already-consumed descendants, including diamonds.
    rows = db.execute("""
        WITH RECURSIVE affected(id) AS (
            SELECT ? UNION SELECT d.task FROM dependencies d JOIN affected a ON d.prerequisite=a.id
        )
        SELECT t.id, t.state, m.project FROM affected a JOIN tasks t ON t.id=a.id
        LEFT JOIN milestones m ON t.milestone=m.id ORDER BY t.rowid
    """, (key,)).fetchall()
    for row in rows:
        if row["state"] in {"working", "review", "accepted"}:
            db.execute("UPDATE tasks SET state='returned' WHERE id=?", (row["id"],))
        if row["project"]:
            db.execute("UPDATE projects SET final_task=NULL WHERE id=?", (row["project"],))
        db.execute("INSERT INTO history(task,at,action,note,role) VALUES (?,?,?,?,?)",
                   (row["id"], now.isoformat(), "reopen" if row["id"] == key else "invalidate",
                    f"{key}: {note}", "personal"))
    return [row["id"] for row in rows]
