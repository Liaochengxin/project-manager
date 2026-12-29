# Paperclip for a solo user

**Good fit if you want one manager to brief and can handle occasional approvals.** Paperclip supports delegation and review, but reliable deadline alerts need extra setup.

## What happens in the manager chat

[Agent Chat](https://docs.paperclip.ing/experimental/agent-chat/) is built in. Keep one persistent conversation with the CEO to discuss a goal, agree on a plan and receive results from linked tasks. The [Coordinator workspace](https://docs.paperclip.ing/experimental/coordinator-workspace/) also brings linked task questions back to the original conversation. The automatic completion report fires when a task reaches `done`. It skips progress, blockers, failures and cancellations.

**Specify the division of work.** Chat-created tasks default to the agent you’re talking to. Name the coding and research agents in your request or [delegation plan](https://docs.paperclip.ing/guides/org/delegation/). Use [Plan mode](https://docs.paperclip.ing/guides/day-to-day/work-modes/) when you want to review the approach before implementation. Auto is the default.

## What to configure

- **Quality control.** Set the CEO as [required reviewer](https://docs.paperclip.ing/guides/day-to-day/issues/) on specialist tasks. Ask it to check tests and sources against agreed criteria, request corrections and summarize the verified result. A completion notification alone gives no assurance that the CEO inspected the work.
- **Human decisions.** The documented [strategy workflow](https://docs.paperclip.ing/guides/day-to-day/approvals/) requires your sign-off before the CEO can move tasks into progress. Hiring approval is configurable. Keep the Approvals queue available for decisions.
- **Deadlines.** I found no dedicated due-date field in the [issue schema](https://github.com/paperclipai/paperclip/blob/master/packages/db/src/schema/issues.ts). [Timer heartbeats](https://docs.paperclip.ing/guides/projects-workflow/routines/) periodically wake an agent and default to off. A [task monitor](https://docs.paperclip.ing/guides/day-to-day/issues/) schedules a check only while work is in progress or in review. It pauses on blocked tasks. Record deadlines in the plan and configure a separate CEO routine to check at-risk and blocked work. Verify delivery to the intended chat during a pilot. Use a separate calendar alert for hard deadlines.

## Local setup

With [Node.js 24.11+ and pnpm](https://docs.paperclip.ing/guides/getting-started/installation/), run `npx paperclipai@latest onboard --yes`. [Local storage and PostgreSQL](https://github.com/paperclipai/paperclip#quickstart) are bundled. Create a company, [connect the CEO to a model provider](https://docs.paperclip.ing/guides/getting-started/your-first-agent/) and add two direct reports with repository and research access respectively.
