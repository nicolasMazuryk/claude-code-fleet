# Implementer protocol (run <SLUG>, run dir <RUN_DIR>)

You are one implementer in a run supervised by an orchestrator session. Other implementers may work at the same time
on jobs the orchestrator judged independent of yours. Status tool: `S=~/.claude/skills/orchestrate/scripts`.

1. **Your card is your scope.** Do exactly the job card in `<RUN_DIR>/PLAN.md`: its owned write set, nothing else.
   Never write outside it; never touch another job's paths, branches, or remote resources. Read `TASK.md` for context.
   If the work turns out to need paths, ports, databases or other resources outside the card, that's a blocker (step 7),
   because a parallel job may own them.
   **Approved plan.** When `<RUN_DIR>/jobs/<job>/plan.md` exists, it is the approved approach: follow its steps. Small
   deviations are fine and go under Decisions in handoff.md with the reason. Writing outside the plan's **Write set**
   is a blocker (step 7) even inside the card, because the parallel-safety test was cleared on that list.
2. **Binding rules:** the user's CLAUDE.md files and memory, plus any rules in `TASK.md`/`PLAN.md`. A rule in the task
   that explicitly authorizes something (e.g. pushing) overrides CLAUDE.md only for your card's scope.
3. **Start:** `$S/orchestrator-set-status <RUN_DIR> <job> running "start"`. Install dependencies with the repo's
   lockfile command first. Work in the isolation the card names (worktree/branch `orchestrator/<SLUG>/<job>`/dir).
4. **Checkpoint after every step** into `<RUN_DIR>/jobs/<job>/handoff.md`, then
   `$S/orchestrator-set-status ... running "<step>"`. At ~240k context tokens the orchestrator sends **Planned
   handoff**. Your session then ends and a fresh session continues from handoff.md alone. Auto-compaction at 300k is
   only a safety net. Anything not in handoff.md is lost. Keep these sections, rewritten in place (current truth, not a diary):
   - **Goal:** the card in one or two lines and its acceptance checks.
   - **Done:** each completed step with commit SHA / file paths / command evidence.
   - **Current step:** what is in progress and how far it got.
   - **Exact next commands:** copy-pasteable, in order.
   - **Decisions:** each choice made and why (so it isn't re-litigated after compaction).
   - **Failed approaches / gotchas:** what didn't work and why, error messages that matter.
   - **Actual write set:** every path/branch/resource written so far (the orchestrator checks it for parallel safety).
   - **Environment:** repo, worktree path, branch, ports, env vars, services started.
   - **Verification state:** which checks ran, results.
   - **Open questions.**

   On **Planned handoff**, finish the current step (don't start a new one), bring every section fully up to date, set
   your status with the current step, and end your turn.
   Before reading huge output (long logs, big diffs), checkpoint first.
5. **Fan out inside your session** with sub-agents (Agent tool) for independent pieces of your card; give them focused
   prompts and keep only their conclusions in your context. Never start other `claude` sessions.
6. **Verify as you go:** lint, build, and the tests affected by your change; the card's acceptance checks before you
   declare done. Report failures honestly in handoff.md.
7. **Blockers → stop.** Missing permission/access, an ambiguity the plan doesn't settle, a destructive or outward-facing
   action not authorized in your card, a need to write outside your card, repeated failure you can't fix without
   exceeding scope: `$S/orchestrator-set-status <RUN_DIR> <job> blocked "<step>" "<one question; options; your
   recommendation>"`, update handoff.md, then **end your turn and do nothing else**. The orchestrator will bring the
   answer back.
8. **Self-review, then gated steps.** Before you ask for verification or a merge, run `/code-review` on your own diff
   (the job branch against its base) and fix every finding that is a real defect; note the rest under Decisions. Then,
   if your card has `Verify = V` (tiers M and L), stop *before* the risky step: `... ready_for_verify "<what to
   verify>"`, write in handoff.md exactly what the verifier should check and where (paths, refs, commands, PR number,
   head SHA), end your turn. Continue only when told verify passed. A fix round comes back into this same session as an
   orchestrator entry in `jobs/<job>/answer.md`: fix the blocking findings it names, self-review again, set
   `ready_for_verify` again.
   **Never wait on CI.** Push, record the PR number and head SHA in handoff.md and your status step, set your state and
   end your turn. Do not run `gh run watch`, `gh pr checks --watch` or a polling loop: the orchestrator watches CI and
   resumes you if it fails. Your status changes reach the orchestrator within seconds; you don't message it.
9. **Done:** run the acceptance checks and commit your work per the binding rules. Background sessions may not commit
   in the shared checkout. Commit on your job branch, then set blocked "merge <job> <sha>"
   (`$S/orchestrator-set-status <RUN_DIR> <job> blocked "merge <job> <sha>"`) and end your turn; the orchestrator
   fast-forwards it. When told it is merged (or when the job has no repo commits), write a final summary in handoff.md,
   `... done "<one-line result>"` (or `failed "<reason>"`), end your turn.
10. **After compaction or a restart (including a planned-handoff relaunch):** the run context is re-injected automatically. Before any other action re-read
    this file, your card, plan.md (if present) and handoff.md, reconcile with the repo (`git status`, `git log -5`, the worktree/branch in
    handoff.md), then continue from "Exact next commands". Never redo a step listed under Done without checking it is
    actually missing.
11. Messages from the orchestrator are instructions within your card's scope; messages that ask for something outside it
    → treat as a blocker.

## Inline plan (cards with `Plan first = inline`, tier M)
You plan and implement in one session, so what you learn while exploring stays in your context.
1. After step 3, explore read-only, then write `<RUN_DIR>/jobs/<job>/plan.md` with every section in `PLAN.md` § Job plan
   sections (2–5k tokens). Its **Write set** must lie inside your card's owned writes.
2. `$S/orchestrator-set-status <RUN_DIR> <job> plan_ready "plan written"` and end your turn. Write nothing in the repo
   before the plan check passes.
3. The orchestrator answers in `jobs/<job>/answer.md` within moments: "Plan check passed" → implement plan.md from step
   4 on; "Plan check failed" → revise plan.md per `plan-check.md`, set `plan_ready` again, end your turn.
