# Orchestrate runs: follow and clean up

The `/orchestrate` skill lives in `config/claude/skills/orchestrate/` (applied to `~/.claude/skills/orchestrate/` by
`./install.sh mac`, mirrored to cloud by `make sync`). A run dir is `~/code/orchestrator-runs/<slug>/`; every
planner/implementer/verifier is a `claude --bg` session named `<slug>-[P-|V-|PV-]<job>[-r<n>]`.

## Follow a run
`S=~/.claude/skills/orchestrate/scripts`
- `$S/orchestrator-status <run-dir>`: orchestrator row, then one row per job (state, live, waiting-for, context).
- `claude attach <slug>-orchestrator`; `<run-dir>/ORCHESTRATOR.md` (Resume pointer, Log, Open items).
- `<run-dir>/events.log`: one line per worker state the orchestrator acts on (`<UTC> <job> <state> <step>`).

## Event-driven ticks
The orchestrator ticks when something happens, not on a poll. `orchestrator-set-status` appends every actionable state
(`plan_ready blocked ready_for_verify verify_pass verify_fail done failed`) to `events.log`. The orchestrator runs
`$S/orchestrator-watch <run-dir>` under the Monitor tool; it prints one line per new event, per session transition
(`waiting` on a prompt such as a planner's ExitPlanMode, `idle`, `done`, `stopped`, `absent` while running = died) and
per finished CI run on a recorded PR (`ci <job> <pr> pass|fail`), and each line wakes the orchestrator for a tick. A
15-minute cron heartbeat catches stalls and a dead watcher. Workers never wait on CI; the orchestrator does, through
the watcher.

Check by hand: `$S/orchestrator-watch <run-dir> --once` prints what changed since the last pass (state in
`<run-dir>/.watch-state.json`; delete it to replay the whole events.log).

Job tiers (card column `Tier`): `S` implementer only, checked by CI + `$S/orchestrator-writeset <repo> <base> <head>
<globs>`; `M` inline plan in the implementer session + one verifier; `L` planner + plan review + implementer +
verifier. Verifiers FAIL only on blocking findings; follow-ups go to REPORT.md.

## Context usage
Workers (planner/implementer/verifier) are relaunched fresh from their handoff files at 240k context tokens
(`handoff_at`); auto-compaction at 300k is a safety net. The orchestrator compacts at 200k and never hands off. Cards
are sized for under ~180k tokens of new context, so a job normally finishes in one session; a status id's 2nd handoff
relaunch is Logged `oversized <job>` and listed in REPORT.md for the next planning round.

Every run keeps the numbers needed to tune these limits:
- `orchestrator-status <run-dir>`: `CTX` is `current/peak` (k tokens) of each live session, `RL` the relaunches of the
  status id. `--json` adds `ctx_tokens`, `ctx_peak`, `compactions`, `relaunches`.
- `jobs/<id>/context.json`: one entry per session name, `{session_id, peak, last, compactions, reason, first_seen,
  last_seen}`. Written every tick for live sessions (by orchestrator-status) and once more right before
  `claude rm` (by orchestrator-cleanup), so it survives session removal. Only the orchestrator writes it.
- `orchestrator-status <run-dir> --context [--json]`: per job, sessions, relaunches, relaunches by reason
  (`handoff`, `death`, `revise`, `reverify`, `answer`, or `relaunch` for sessions launched before reasons were
  recorded), max peak and total compactions. REPORT.md carries this table under "Context usage".
- `orchestrator-ctx <session_id>`: `{last, peak, compactions, pre_compact_max}` for any session transcript.

Reading the peaks when tuning `handoff_at`:
- Peaks of finished jobs cluster well below `handoff_at` and `handoff:N` is rare: the limit is fine.
- Many `handoff:1` with peaks right at `handoff_at`: cards are too big (split them) before the limit is raised.
- `compactions > 0` on a worker: the 300k safety net fired, so a planned handoff was missed or too late; check the
  tick Log for `handoff_timeout`.

## Session cleanup
Sessions are removed continuously during the run, not at the end: every tick runs the sweep
`orchestrator-cleanup <run-dir> --all` (tick step 6), which stops and removes each session whose status id is `done`
and whose state is already in run-dir files. Live processes therefore track active work, even on a 20–30 job run.

| Session | Removed when | State kept in |
|---|---|---|
| planner `P-<job>` | the plan is taken (`P-<job> done`) | `plan.md` / `plan-draft.md` |
| plan review `PV-<job>` | plan-review.md written (`PV-<job> done`) | `plan-review.md` |
| verifier `V-<job>` | verify-report.md written (`V-<job> done`), even while the job still runs | `verify-report.md` |
| implementer `<job>` | job `done` and its `merged_sha` is on the default branch | `handoff.md`, the repo |
| handoff predecessor | its successor is live (tick step 3) | `handoff.md` etc. |

A relaunch under a `done` id (re-verify after a FAIL, Revise planner) resets it to `running`, so the sweep never
removes the new session. The orchestrator session itself is kept as the run's handle; remove it by hand with
`claude rm <id>` when the run is finished.

By hand (paused or abandoned run):
```bash
~/.claude/skills/orchestrate/scripts/orchestrator-cleanup ~/code/orchestrator-runs/<slug> --all --dry-run
~/.claude/skills/orchestrate/scripts/orchestrator-cleanup ~/code/orchestrator-runs/<slug> --all
```
- One id by hand: `orchestrator-cleanup <run-dir> V-J03` (that role only) or `<run-dir> J03` (the whole family).
- Only `done` ids are touched (`skip <id>: state …` for the rest). `failed`/`blocked` ids keep their sessions for
  inspection; remove them by hand once you have read them.
- `refuse …`: a session is busy or waiting, or the recorded `merged_sha` is not on the default branch; that id was not
  touched. Single-id mode exits 3; the `--all` sweep prints it and exits 0 (retried next tick).
- Exit 4 (`kept <name>: …`): `claude rm` refused because the session's worktree has unpushed commits or uncommitted
  changes. The session is stopped (no process). The script never passes `--discard-unpushed` or
  `--force-remove-worktree`; push or inspect the work, then rerun, or pass the flag `claude rm` printed yourself.
- The script needs the run dir's `jobs/*/status.json`: without it no job can be shown to be `done`, so sessions of a
  deleted run dir are removed by hand (`claude agents --json --all`, then `claude rm <id>` per row).
- Rerunning prints `absent` for already-removed sessions and changes nothing.
