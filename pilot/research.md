# When to check blocked Paperclip tasks

**Recommendation.** As soon as a manager learns of a blocker, record the owner, next action and next check. Independently review open tasks at each checkpoint and at the delivery deadline to catch unreported blockers. Escalate a credible deadline risk immediately. If the deadline passes without a reviewed deliverable, report the missed deadline and remaining work ([README.md, lines 30–32](../README.md#L30-L32) and [line 46](../README.md#L46)).

**Why a separate check is needed**

- A linked question can reach the original chat, but the automatic completion report fires only at `done` and skips blockers ([paperclip.md, line 7](../paperclip.md#L7), [README.md, line 11](../README.md#L11)).
- The task monitor schedules checks only during active work or review. It pauses while the task is blocked ([paperclip.md, line 15](../paperclip.md#L15)).

**Limits.** This desk check covers only the two local notes. They describe a gap in automatic reporting. No live missed alert was observed, and this check did not run a timer or test chat delivery ([README.md, line 13](../README.md#L13)).
