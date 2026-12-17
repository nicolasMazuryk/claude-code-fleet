# PLAN.md template (orchestration plan)

Keep it scannable. Reference the source plan's sections instead of copying them.

```markdown
# <Title>: orchestrated execution

## Context
Why, what the outcome is, source plan/task (path or TASK.md), binding rules (user CLAUDE.md, task overrides,
e.g. "pushing to default branch authorized by source §0").

## Settings
slug: <slug> · run dir: <dir> · max sessions: 8 · ticks: watcher events + 15m heartbeat · handoff at: 240k (workers) · compact at: workers 300k, orchestrator 200k · permission mode: auto (planners: plan)
orchestrator: opus/medium · planner: sonnet/high · implementer: sonnet/medium · verifier: sonnet/medium · s-tier: sonnet/medium

## Preflight
Run before approval (SKILL.md Plan mode step 3); one line per check, command → result:
- `<doctor command, worker profile>` → ok | FAIL <reason>
- token scopes for push / PR / commit status / CI read / merge → ok | missing <scope>
- `git config core.hooksPath` → <value>; `<install command>` in a fresh worktree → ok
- trusted workspaces for every job cwd → ok
Owner actions (one numbered ask, before launch): every failed check only the owner can fix, plus every action a job
schedules (setup template applied, guard session opened, scope granted), each with exact commands and what success
looks like. Empty → "none".

## Dependency graph
Edges (`A → B` = B needs A done and verified), one per line, with the kind (data / interface / build / knowledge):
- J00 → J01 (interface: J01 consumes the API types J00 defines)
- J01 ⇢ J03 (pipelined: J03 reads J01's output, disjoint writes; J03 starts once J01 has verify_pass)
- …
Critical path: J00 → J01 → J04 → JNN → JZZ.

## Jobs
| Job | Tier | Scope (source refs) | cwd / isolation | Writes (owned) | Depends on | Parallel with / why safe | Gate | Acceptance checks | Verify | Plan first | Fan-out hint |
|---|---|---|---|---|---|---|---|---|---|---|---|
| J00 <name> | L | … | <dir>, worktree `orchestrator/<slug>/J00` | … | – | – (foundation, runs alone) | – | … | V | yes+review | … |
| J01 <name> | M | … | … | … | J00 | J02: disjoint dirs, no shared ports/DB, both consume frozen J00 contract | – | … | V | inline | … |
| J02 <name> | S | … | … | `src/x/**` | J00 | J01: … | – | … | CI + writeset | no | – |
| … |
| JI1 integrate-S2 | S | merge S2 branches in order, full suite | | | S2 jobs | – | – | full suite green | – | no | – |
| JNN integrate | S | final merge, full suite | | | all code jobs | – | – | full suite green | – | no | – |
| JZZ e2e-verify | – | whole-task acceptance + REPORT inputs | | read-only | everything | – | – | … | – | no | per-area |

Queue order when a slot frees: verifiers first, then launchable jobs in critical-path order.

## Stages
- E0 Bootstrap (orchestrator only): run dir, preconditions, loop.
- S1 Foundations: J00 (alone). Exit: J00 verified.
- S2 …: J01 ∥ J02 (parallel-safe, see cards), then JI1. Exit: JI1 green.
- S3 …: J03 (sequential: depends on J01's findings).
- …
- Sn E2E verify → REPORT.md. (Delayed checks, if any: when and what.)

## Human gates
G1 … (job, what the user decides, which downstream jobs it holds). Ad-hoc: any implementer blocker or permission
prompt holds that job's dependents.

## Verification
Per-job verifiers (what they check, before which risky step or which dependents); final e2e criteria.

## Job plan sections
Every `jobs/<job>/plan.md` (planner or inline) contains these sections; the orchestrator's plan check enforces them.
Target length 2–5k tokens.
1. Goal and acceptance checks.
2. Approach and why.
3. Steps: numbered, each with its files and commands.
4. Write set: exact paths, branches and remote resources.
5. Runtime resources: ports, databases, caches, toolchains, paid or rate-limited APIs.
6. Risks and mitigations.
7. Test commands.
8. Deviations from the card: empty, or each one justified.
9. Open questions.
```

## Job card rules
- **Writes (owned)** must not overlap between jobs in the same stage.
- **Parallel with / why safe** names each job it may run alongside and states how all five parallel-safety conditions
  hold (SKILL.md). Blank or uncertain → the job runs alone or after the other.
- **Depends on** lists every dependency edge; a job never starts before its dependencies are done and verified.
- **Acceptance checks** are commands or observable facts, not adjectives ("`pnpm test --filter api` passes",
  "`gitleaks detect` clean", "README renders on GitHub").
- **Tier** sizes the ceremony; pick the smallest tier that is safe:
  - `S`: ≤3 files, a clear fix, nothing others build on, nothing hard to undo. Plan first `no`; Verify `CI +
    writeset` (CI green on the exact head and `orchestrator-writeset` against the card's write globs, run by the
    orchestrator). The implementer self-reviews with `/code-review`. No planner, no verifier session.
  - `M`: other non-trivial work. Plan first `inline` (the implementer writes plan.md, the orchestrator checks it, the
    same session implements); Verify = V (one verifier).
  - `L`: risky (release, rollback, deploy, data, migrations, auth, guard/gate code) or a foundation others build on.
    Plan first `yes+review`; Verify = V.
- **Verify = V** for every M and L job; the verifier runs *before* the job's risky step or merge, and before dependents
  start (the implementer stops at `ready_for_verify`). Its PASS is final for that head: non-blocking findings go to
  REPORT.md.
- **Size:** ~30–60 min of agent work and under ~180k tokens of new context (files read, tool output, edits, test
  logs), which leaves ~60k of headroom below the 240k handoff. A job that will need more than one handoff is split
  into a dependency chain at a natural boundary, or marked "fan out sub-agents" when the bulk is parallel reading.
- A job that only reads (drafts, research) still owns its output paths.
- Cards never say 'main checkout' for repo writes. Each job writes in a worktree on orchestrator/<slug>/<job>, and the
  orchestrator fast-forwards it into the default branch after verification.
- **Plan first** follows the tier. Planning in a separate planner session costs 5–10 minutes and throws away its
  exploration context, so only L jobs use it.
  - `no` (S, integration, e2e-verify): no plan.
  - `inline` (M): the implementer writes `jobs/<job>/plan.md` first in its own session (IMPLEMENTER.md Inline plan).
  - `yes+review` (L): a plan-mode planner writes plan.md, the orchestrator's plan check and a plan-review verifier
    check it (missing detail becomes binding amendments, not a relaunch), then a fresh implementer implements it.
  - `yes` (L without plan review): only when the card says why the review adds nothing.
