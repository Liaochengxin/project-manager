# Personal assistant pilot

26 December 2026 · Local T3 project

**The Personal Assistant coordinated two persistent department conversations, reviewed their outputs, and unlocked a dependent report.** Neither department needed the user to relay instructions. Both T3 runs recovered from an initial provider timeout without a duplicate assignment.

## What ran live

- The Personal Assistant created two independent assignments and a report that depended on both. An early attempt to start the report failed because neither assignment had been accepted.
- Research delegated a read-only source check to a temporary worker. The manager verified the references and submitted [a recommendation](research.md). The Personal Assistant checked the reporting gap and paused monitor against [the local source](../paperclip.md#L7) and its [deadline discussion](../paperclip.md#L15).
- Engineering submitted [four integration tests](../tests/test_board.py). The Personal Assistant inspected them and reran all six tests including [two coordination tests](../tests/test_coordination.py). All passed.
- Each manager used the same local board in a separate process. Each left its assignment in review. The Personal Assistant recorded the acceptance decisions before starting this report.

Inspect the audit trail with `python3 board.py list --all` and `python3 board.py show pilot-report`. The individual records `pilot-research` and `pilot-engineering` include the corresponding T3 run references.

## What the tests establish

Run `python3 -m unittest discover -s tests -v`. The tests use temporary databases. They cover overdue blocked tasks, dependency release after acceptance, premature acceptance, duplicate and competing starts, revision history, persistence across processes, offset-aware dates and partial date changes. The example in [the manual](../MANUAL.md) also exercised a returned draft and a second submission.

## Limits

The blocked-deadline tests use past timestamps. No background reminder, external message or unattended T3 restart was tested. A manager must run to act on alerts. A shared SQLite database enforces task transitions. It does not authenticate individual reviewers. Manager roles are instructions in this project. No other projects were enrolled.
