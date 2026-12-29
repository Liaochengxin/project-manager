# Shared project state

The managers share one local SQLite database, `board.sqlite3`, in this directory. Use [the board commands](../MANUAL.md) to inspect or update it. The database is ignored by Git. Task notes and artifact locations are stored locally in plain text. Back up the database and artifacts together if moving the project. The manager directory contains environment-specific T3 thread links.
