"""Append-only global preferences and project knowledge and decisions."""

SCHEMA = """
CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY,
    project TEXT REFERENCES projects(id),
    kind TEXT NOT NULL, key TEXT NOT NULL, version INTEGER NOT NULL,
    value TEXT NOT NULL, source TEXT NOT NULL, role TEXT NOT NULL, at TEXT NOT NULL,
    CHECK ((kind = 'preference' AND project IS NULL) OR
           (kind IN ('knowledge', 'decision') AND project IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS memory_versions ON memories(project, kind, key, version);
"""

WRITERS = {
    "preference": ("personal",),
    "decision": ("personal",),
    "knowledge": ("personal", "research", "engineering"),
}


def register(commands, nonempty):
    remember = commands.add_parser("remember")
    remember.add_argument("kind", choices=tuple(WRITERS))
    remember.add_argument("key", type=nonempty)
    remember.add_argument("value", type=nonempty)
    remember.add_argument("--source", type=nonempty, required=True)
    remember.add_argument("--project", type=nonempty)

    recall = commands.add_parser("recall")
    recall.add_argument("--project", type=nonempty)
    recall.add_argument("--history", action="store_true")


def execute(db, args, now):
    project = args.project
    if project is not None:
        if not project.strip() or not db.execute(
            "SELECT 1 FROM projects WHERE id = ?", (project,)
        ).fetchone():
            raise ValueError(f"unknown project {project}")

    if args.action == "recall":
        # Insertion order also distinguishes writes with identical timestamps.
        query = "SELECT * FROM memories WHERE project IS NULL OR project = ?"
        if not args.history:
            query = """
                SELECT * FROM memories WHERE id IN (
                    SELECT MAX(id) FROM memories WHERE project IS NULL OR project = ?
                    GROUP BY project, kind, key
                )
            """
        return [dict(row) for row in db.execute(query + " ORDER BY id", (project,))]

    if args.action != "remember" or args.kind not in WRITERS:
        raise ValueError("unknown memory action or kind")
    return record(db, now, project, args.kind, args.key, args.value, args.source, args.role)


def record(db, now, project, kind, key, value, source, role):
    if role not in WRITERS[kind]:
        raise ValueError(f"writing {kind} requires role {' or '.join(WRITERS[kind])}")
    if kind == "preference" and project is not None:
        raise ValueError("preference is global")
    if kind != "preference" and project is None:
        raise ValueError(f"{kind} requires --project")
    for field, content in (("key", key), ("value", value), ("source", source)):
        if not content or not content.strip():
            raise ValueError(f"{field} cannot be blank")

    cursor = db.execute("""
        INSERT INTO memories (project, kind, key, value, source, role, at, version)
        SELECT :project, :kind, :key, :value, :source, :role, :at, COALESCE(MAX(version), 0) + 1
        FROM memories WHERE project IS :project AND kind = :kind AND key = :key
    """, {"project": project, "kind": kind, "key": key, "value": value, "source": source,
          "role": role, "at": now.isoformat()})
    return dict(db.execute("SELECT * FROM memories WHERE id = ?", (cursor.lastrowid,)).fetchone())
