---
name: orchestrate
disable-model-invocation: true
description: Run a big task or an existing Claude Code plan end-to-end with the orchestrator → (planner →) implementers pattern, the way a principal engineer would. One orchestrator Claude Code session (opus, effort medium by default) builds a dependency graph, executes the work in correct dependency order, and runs in parallel only the jobs that pass a strict parallel-safety test (up to 8 background sessions; each may use its own sub-agents), sequential wherever that yields a better result. Non-trivial jobs are first planned by a plan-mode planner session (sonnet, effort high), checked (and optionally reviewed) against their exact write set, then implemented by a fresh implementer session (sonnet, effort medium) from the approved plan. Model and effort are configurable per role (orchestrator, planner, implementer, verifier). Quality over speed. It monitors sessions every 3 minutes, relaunches planner/implementer/verifier sessions fresh from handoff notes at 240k context tokens (auto-compaction at 300k is only a safety net), auto-compacts the orchestrator itself at 200k with run context re-injected, pauses the session that needs human input and holds everything that depends on it, runs independent verifier sessions, integrates incrementally, and drives the task to verified completion. Use when the user says "orchestrate", "/orchestrate <task|plan.md>", "run this plan with parallel agents/sessions", "orchestrator-implementer", or hands over a large multi-part task to execute autonomously. Not for small single-session tasks.
argument-hint: "<task text | path/to/plan.md> [--go] [--max N] [--run-dir DIR] [--orchestrator M/E] [--planner M/E] [--implementer M/E] [--verifier M/E]   |   run <run-dir>"
---

# Orchestrate: orchestrator → (planner →) implementer sessions

Topology (fixed): **orchestrator session → (planner session →) implementer sessions → (optional) sub-agents inside each
implementer**. Planners, implementers and verifiers are separate `claude --bg` sessions, never sub-agents of the
orchestrator. The orchestrator never implements; no session it launches launches other `claude` sessions.

A plan-first job runs in four steps: (1) a **planner** session explores read-only in real plan mode and ends by calling
ExitPlanMode; (2) the orchestrator takes the plan from the transcript (`orchestrator-plan`) and stops the planner, which
rejects the plan; (3) the orchestrator checks the plan's scope and runs the parallel-safety test on the plan's exact
write set, and a plan-review verifier reviews it when the card asks; (4) a **fresh implementer** session implements
`jobs/<job>/plan.md`. The fresh launch keeps exploration noise out of the implementer's context.

**Principle: quality > speed.** Execute the task the way a principal engineer would: correct dependency order,
foundations before consumers, verified at every boundary. Parallelize only what is provably safe to parallelize; that
is where the speed comes from, and only after correctness is ensured. A sequential chain is the right plan whenever it
yields a better result.

Defaults (the user may override any in the request):

| Setting | Default | Override |
|---|---|---|
| Orchestrator model/effort | opus / medium | `--orchestrator opus/high` |
| Planner model/effort | sonnet / high | `--planner sonnet/high` |
| Implementer model/effort | sonnet / medium | `--implementer sonnet/medium` |
| Verifier model/effort (code verify + plan review) | sonnet / medium | `--verifier sonnet/medium` |
| Max live planner+implementer+verifier sessions | 8 (a ceiling, not a target) | `--max N` |
| Monitor tick | every 3 min | |
| Worker planned handoff (planner/implementer/verifier) | 240k context tokens → fresh relaunch | |
| Worker auto-compact (safety net) | 300k (`--autocompact 300k`) | |
| Orchestrator auto-compact | 200k (`--autocompact 200k`); all state is in files | |
| Permission mode | `auto`; planners `plan` | |
| Run dir | `~/code/orchestrator-runs/<slug>/` | `--run-dir DIR` |
| Session name prefix | `<slug>-` (orchestrator: `<slug>-orchestrator`) | |

Plain-language overrides ("orchestrator opus high", "planners on opus") work too. Valid efforts: low, medium, high,
xhigh, max. The resolved values go into PLAN.md `## Settings`; every launch reads its role's model/effort from there.

Scripts (in this skill's `scripts/`, call by absolute path `~/.claude/skills/orchestrate/scripts/...`):
- `orchestrator-launch [--plan] [--reason R] <run-dir> <job> <cwd> <model> <effort> <prompt> [compact_at]`: start a bg
  session with `--autocompact <compact_at>` (default 300k) and the post-compaction hook, and record it in the job's
  status. `--plan` starts it in plan mode (planners `P-<job>`); otherwise `auto`. `--reason
  initial|handoff|revise|reverify|death|answer` (default `initial`) is stored on its `sessions[]` entry.
- `orchestrator-plan <run-dir> <job>`: read planner `P-<job>`'s transcript. `ready <path>` (ExitPlanMode pending; the
  plan is written to `jobs/<job>/plan.md`), `asking` + the question (AskUserQuestion pending), or `none`.
- `orchestrator-set-status <run-dir> <job> <state> "<step>" ["<needs_input>"] [--field key=value]...`:
  implementers/verifiers update their status; the orchestrator records `merged_sha`/`merged_repo` with `--field`.
- `orchestrator-cleanup <run-dir> <id>|--all [--dry-run]`: stop and `claude rm` the sessions of a `done` status id,
  all `-r<n>` relaunches and the `sessions[]` history in its status.json included. A role id (`P-`/`V-`/`PV-<job>`)
  covers only that role; a base `<job>` covers its whole family. Refuses (exit 3, nothing touched) unless the id is
  `done`, no session is busy or waiting, and (base id) a recorded `merged_sha` is on the default branch. A `claude rm`
  refusal (unpushed commits, dirty worktree) leaves the session stopped and exits 4 with `kept <name>: <reason>`.
  Prints `removed|kept|absent <name> <id>`; idempotent. `--all` is the per-tick sweep: every `done` id, refusals
  retried next tick (exit 0 unless something was kept); never the orchestrator session.
- `orchestrator-status <run-dir> [--json]`: one row for the orchestrator session itself, then one per job: role
  (planner/implementer/verifier), live state, waiting-for, context tokens (`ctx_tokens` current, `ctx_peak`),
  `compactions`, `relaunches`, job state, minutes since update, and `plan: ready|asking|none` for live planners. It
  records each live session's context numbers in `jobs/<id>/context.json`. `--context [--json]`: per-job context
  summary of the run (sessions, relaunches by reason, max peak, compactions), removed sessions included.
- `orchestrator-ctx <session_id>`: `{last, peak, compactions, pre_compact_max}` from the session's transcript.
  `--record <run-dir> <id> <name> <session_id>` also merges them into `jobs/<id>/context.json`.
- `orchestrator-recontext <run-dir> <job|P-job|V-job|PV-job|orchestrator>`: the run context re-injected after compaction (it runs as
  a SessionStart `compact` hook). `--settings <run-dir> <job>` prints the `--settings` JSON that installs that hook.
- `orchestrator-answer <run-dir> <job> "<text>"|-`: append the user's answer verbatim (UTC header) to
  `jobs/<job>/answer.md`, then restart the job's recorded session: stopped/idle → `claude --resume <id> --bg` from the
  job cwd; alive but blocked/waiting → `claude stop`, then resume; working → never resumed (a resume of a running
  session forks a duplicate), prints the SendMessage text and exits 10. Sets the job `running`. Exit 3: no session
  recorded (relaunch from handoff.md).

Modes. Read the argument: `run <dir>` → **Run mode**. `answer <job> "<text>" [--run-dir DIR]` → **Answer**. Anything
else → **Plan mode**.

## Answer (`/orchestrate answer <job> "<text>"`)
Run dir: `--run-dir`, else the current directory if it holds `PLAN.md` and `jobs/`, else ask. Then:
1. `~/.claude/skills/orchestrate/scripts/orchestrator-answer <run-dir> <job> "<text>"` with the user's words exactly
   (pass them via `-` and stdin when they contain quotes or newlines). Exit 10 → SendMessage the printed text to the
   printed session name (exact ListAgents name). Exit 3 → relaunch per `references/tick.md` step 3 (Resume prompt, `--reason answer`).
2. Remove the job from "Pending decisions" in `ORCHESTRATOR.md`, release its held dependents, Log the answer.
3. Re-arm the loop if CronList shows no tick task for this run: CronCreate `*/3 * * * *`, recurring, prompt
   `Run one orchestrator tick for <run-dir> per the orchestrate skill references/tick.md`. Then run one tick now.

---

## Plan mode (in the user's current session)

Goal: turn the task into an approved orchestration plan, then hand it to a background orchestrator.

1. **Understand the task.** If it's a path, read the plan fully. Read the repos/files it touches (use Explore sub-agents
   for wide sweeps). Read the user's CLAUDE.md files and memory: their git/push/test rules bind every session unless the
   task explicitly overrides them.
2. **Design the jobs** using `references/plan-template.md` (structure) and these rules:
   - **Dependency graph first.** List every real dependency between pieces of work: data (B reads what A produces),
     interface (B consumes A's types/API/schema/config), build/deploy order, and knowledge (A's findings decide how B is
     done). Find the critical path. The graph, not the session cap, decides what may run when.
   - **Foundations sequential.** Contracts, shared types, schemas, config formats, scaffolding and migrations are single
     jobs that run and are verified before anything that consumes them starts.
   - **Parallel-safety test.** Two jobs may run at the same time only if ALL hold:
     1. Disjoint write sets: no shared path, branch, lockfile, migration sequence, generated file, or remote resource.
     2. No shared runtime resources: ports, databases, caches, global installs/toolchains, rate-limited or paid APIs.
     3. Every contract both consume is frozen and verified.
     4. Neither job's outcome can change how the other should be done.
     5. Each can be integrated and tested on its own.

     If any is false or unknown, the jobs form a dependency chain instead. Each card records why it passes.
   - **Sequential when better.** Tightly coupled changes, exploratory work whose result shapes the next step, and work
     where coordination/merge cost exceeds the time saved are one job or a chain, never forced into parallel.
   - **Disjoint ownership.** A job owns its write set; shared things get one owner job or a dependency edge.
   - **Same-repo code work:** each job in its own git worktree on branch `orchestrator/<slug>/<job>`. The implementer
     commits there and sets `blocked "merge <job> <sha>"`; the orchestrator fast-forwards it into the default branch
     after verification (`references/tick.md` step 2, merge requests).
   - **Integrate incrementally.** After each parallel stage that touches the same repo, an integration job merges the
     stage's branches in dependency order and runs the full suite before any dependent job starts. A final integration
     job and the e2e verify job close the plan.
   - **Right-size:** a job is ~30–60 min of agent work and **under ~180k tokens of new context** (files read, tool
     output, edits, test logs). That leaves ~60k of headroom (protocol, card, plan, handoff writes) below the 240k
     handoff, so the job finishes in one session. A card expected to need more is split into a dependency chain at a
     natural boundary, or marked "fan out sub-agents" when the bulk is parallel reading. A card that hands off
     repeatedly is a sizing defect, not a limit problem. Merge tiny jobs. Critical-path jobs go first in the queue.
   - **Stages:** group jobs into stages in dependency order; a stage contains only jobs that pass the parallel-safety
     test pairwise. A stage of one job is normal.
   - **Human gates** for anything irreversible or outward-facing the task doesn't explicitly authorize (push, publish,
     deploy, delete, spend money, message people, visibility changes), plus drafts the user asked to review.
   - **Plan first** (card column, rules in `references/plan-template.md`): `no` for small or mechanical jobs,
     integration and e2e-verify jobs; `yes` for other non-trivial jobs; `yes+review` for jobs others depend on and
     jobs with Verify = V.
   - **Verification:** every job has concrete acceptance checks. Every job that changes something outward-facing or
     risky gets an independent **verifier** session before the risky step. Every job others depend on is verified before
     its dependents start. The plan ends with an **e2e verify** job.
   - **Settings:** resolve each role's model/effort from the defaults and the user's overrides into `## Settings`.
3. **Write the run dir:** `TASK.md` (verbatim task or a pointer + copy of the plan), `PLAN.md` (the orchestration plan),
   and `IMPLEMENTER.md` + `VERIFIER.md` copied from `references/` with `<RUN_DIR>`/`<SLUG>` filled in and any
   task-specific binding rules appended. If the user asked for the plan to live in a specific file, also write it there.
4. **Approval.** Show the dependency graph, stages, jobs and gates summary. In plan mode use ExitPlanMode; otherwise ask
   once with AskUserQuestion. Skip only if the user passed `--go` or said to start without asking.
5. **Launch the orchestrator** (from the run dir) with the orchestrator model/effort from `## Settings`:
   ```
   S=~/.claude/skills/orchestrate/scripts
   cd <run-dir> && claude --bg -n <slug>-orchestrator --model <model> --effort <effort> --permission-mode auto \
     --autocompact 200k --settings "$($S/orchestrator-recontext --settings <run-dir> orchestrator)" \
     "/orchestrate run <run-dir>"
   ```
   The orchestrator keeps `--autocompact 200k`: its state is in files and the Resume pointer is rewritten every tick,
   so compaction costs it almost nothing and keeps each tick small.
   Every job `cwd` and the run dir must be inside a **trusted workspace** (`claude --bg` refuses otherwise with
   "Workspace not trusted"); `~/code/...` is trusted. Check this before launching; if a cwd isn't trusted, ask the
   user to run `claude` there once and accept the prompt.
   Tell the user how to follow it: `claude agents`, `claude attach <slug>-orchestrator`, `<run-dir>/ORCHESTRATOR.md`,
   `~/.claude/skills/orchestrate/scripts/orchestrator-status <run-dir>`, and that answers to questions can be given by
   attaching to the orchestrator or by writing `<run-dir>/jobs/<job>/answer.md`. The orchestrator removes each session
   as soon as it is finished (every tick); `~/.claude/skills/orchestrate/scripts/orchestrator-cleanup <run-dir> --all
   [--dry-run]` does it by hand (e.g. for a paused run).

---

## Run mode (`/orchestrate run <run-dir>`, the orchestrator session)

1. **Bootstrap (E0).** Read `PLAN.md`, `TASK.md`, `IMPLEMENTER.md`, `VERIFIER.md`. Create `ORCHESTRATOR.md` and
   `jobs/<job>/status.json` (`state: queued`) for every job. `ORCHESTRATOR.md` starts with a **Resume pointer** block
   (current stage; live sessions with ids; pending decisions; last decision + why; next intended action), then Queue,
   Slots, Gates, Pending decisions, Log. Check preconditions the plan names (auth scopes, tools, disk). If a resumed run:
   trust `status.json` + `handoff.md` files, reconcile with `orchestrator-status`, never relaunch a job that is live.
2. **Start the loop:** invoke the `loop` skill with `3m Run one orchestrator tick for <run-dir> per the orchestrate
   skill references/tick.md`. Then run the first tick immediately.
3. **Each tick:** follow `references/tick.md` exactly. Keep tick output to a few lines; all state lives in files, and
   the Resume pointer is current at the end of every tick. Every tick ends its dispatch with the cleanup sweep
   (`orchestrator-cleanup <run-dir> --all`), which removes each finished planner, verifier and merged implementer
   session right away, so a 20–30 job run never piles up idle processes.
4. **Finish:** when the e2e verify job PASSes and no gate is open: run a last sweep
   `~/.claude/skills/orchestrate/scripts/orchestrator-cleanup <run-dir> --all` and Log its output; write
   `<run-dir>/REPORT.md` (what was done, where it lives, verification evidence, open items, including every `kept`
   session, skipped job and `oversized` job, and a "Context usage" section with the
   `~/.claude/skills/orchestrate/scripts/orchestrator-status <run-dir> --context` table); schedule any delayed checks the plan asks for, stop the loop, and end with a
   `result:` line. If the task proves impossible, write `failed:` with the reason. The orchestrator's own session is
   never cleaned up: it stays as the run's handle.

### Non-negotiables for the orchestrator
- Never approve a permission prompt or make a gated decision on the user's behalf. Pause that session.
- **The orchestrator never approves ExitPlanMode.** Stopping a planner at ExitPlanMode is a rejection, never an
  approval; the plan is taken from the transcript.
- A `Plan first = yes*` implementer launches only from an approved `jobs/<job>/plan.md` (state `plan_approved`).
- **Dependency order is absolute.** A job launches only when every job it depends on is `done` and verified, its stage
  is open, and it passes the parallel-safety test against every live session. When in doubt, wait: an empty slot costs
  time, a wrong parallel launch costs correctness.
- **Blocking escalation holds dependents.** While the user owes anything (access, a decision, a manual action) on a job,
  every job downstream of it in the dependency graph waits, not even in a "prepare-only" mode. Independent jobs that
  pass the parallel-safety test keep running and launching, but only if the pending answer cannot change their work;
  if in doubt, they wait too. When nothing launchable remains except work behind the decision, escalate and pause the
  loop (stop ticking until the user answers); resume only after the items are confirmed done and the affected job
  verifies.
- Never exceed the session cap. Blocked sessions are stopped (`claude stop`) so they don't hold a slot.
- Clean up only `done` status ids (`orchestrator-cleanup`); never pass `--discard-unpushed` or `--force-remove-worktree` to
  `claude rm`.
- Never let anything outward-facing happen before its verifier PASSes.
- Do no implementation yourself; read-only checks are fine.
- Relay the user's answers verbatim into `answer.md`, then resume the session.
