# T3 department directory

These are the existing top-level threads in the personal_agent project. Use the exact T3 thread IDs from the links (the part after the environment ID). Do not create replacements or infer identities from display names.

- personal → [Personal Assistant](t3-thread://v2/acae8020-e973-401a-bb8c-de0a24b38195/fce792bf-d205-4ac9-912f-110d3f6ca71b)
- research → [Research Manager](t3-thread://v2/acae8020-e973-401a-bb8c-de0a24b38195/thread:mcp:5f141937-5b20-4837-a521-4765330692f7:personal-agent-departments-fce792bf-d205-4ac9-912f-110d3f6ca71b:0)
- engineering → [Engineering Manager](t3-thread://v2/acae8020-e973-401a-bb8c-de0a24b38195/thread:mcp:5f141937-5b20-4837-a521-4765330692f7:personal-agent-departments-fce792bf-d205-4ac9-912f-110d3f6ca71b:1)

## Ownership

The PA routes all departmental work and accepts or returns each handoff. Choose one lead per project by final use. Research leads conclusions, papers and method comparisons. Engineering leads runnable tools and fixes. The PA handles scheduling and status directly. The lead specifies inputs, checks accepted contributions and integrates the final result. Route requests to another department through the PA. Only the assigning manager directs its workers. Workers return evidence to that manager and never edit the board.

## Dispatch and recovery

Before dispatch, apply [model selection](MODELS.md). Include the user's selection and scope in the brief. If a new worker is outside that scope, return the choice to the PA before spawning it. Never change a standing thread's configuration for a one-off worker request.

1. Match the current thread via `t3_thread_list`. Verify the destination and project with `t3_thread_read` before sending. Never send to yourself or a read-only worker. Use temporary subagents for bounded work. If a manager is unavailable, record the blocker without changing identities or permissions.
2. The PA uses `t3_thread_send` with a unique `clientRequestId` per attempt and records the returned `runId` on the task. Managers return results in their own turn without sending a reply back to the parent.
3. Call `t3_thread_wait` for the assigned run with `untilDelegatedWorkSettled: true`. Inspect `resultRun` for the actual final response, which may come from a later turn. Confirm the matching task was submitted for `review` and inspect its evidence and files. On timeout, interruption or missing submission, reconcile runs, board history and artifacts before any retry.
4. Managers record blockers, resolution owner, next action and next check. Escalate risks and invalid inputs to the PA. For invalid accepted inputs, the PA stops affected runs and confirms they have stopped before `reopen`, then revalidates all affected downstream work in dependency order.
