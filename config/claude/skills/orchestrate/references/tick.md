# Orchestrator tick (on every watcher event, plus a 15-minute heartbeat)

`S=~/.claude/skills/orchestrate/scripts`, `R=<run-dir>`.

A tick runs when the `orchestrator-watch` Monitor prints a line (`event …`, `session …`, `ci …`) and on the heartbeat.
Act on the lines that woke you first; the full observe below catches everything else. Each tick acts on every
actionable item it finds, so a batch of events needs one tick, not one per line.

1. **Observe.** `$S/orchestrator-status $R --json`. Row `orchestrator` is this session; every other row is a job with
   `role`, `live` (busy/idle/waiting/absent), `waiting_for`, `ctx_tokens`, `ctx_peak`, `compactions`, `relaunches`, `state`, `step`, `age_min`, `needs_input`,
   and for live planners `plan` (ready/asking/none). Also check `jobs/*/answer.md` newer than the job's last resume.
   If the watcher Monitor is not live (it expired or died), re-arm it now (SKILL.md Run mode step 2).
   Bookkeeping writes this session makes with `orchestrator-set-status` pass `--no-notify`, so they don't wake it.

2. **Human input needed.** Triggers: `state == blocked` (except a merge request, below); `waiting_for` mentions a permission prompt (except a planner
   with `plan: ready`, which waits on ExitPlanMode and is handled in step 5); or the transcript
   tail (`claude logs <name>`) shows the session about to do something destructive/outward-facing outside its card.
   - Do not approve or answer it yourself. `claude stop <id>` that session (frees the slot; conversation kept).
   - Set its state to `blocked` (if not already) with the question in `needs_input`.
   - Add it to "Pending decisions" in `ORCHESTRATOR.md`, mark every job downstream of it in the dependency graph as
     held, and notify the user with a line in your output (Agent View turns it into a presence-gated ntfy push; never use PushNotification):
     `needs input: <job>: <question> | options: … | recommend: …`.
   - Independent jobs continue and may launch per step 5; held jobs do not (SKILL.md "Blocking escalation").
   - When the user answers in this session (or `/orchestrate answer <job> "<text>"`): `$S/orchestrator-answer $R <job>
     "<text>"` (verbatim; `-` + stdin for quotes/newlines). It appends to `answer.md` and restarts the session safely
     (stop + resume when blocked/idle; exit 10 = still working → SendMessage the printed text; never `--resume` a
     running session). When the user wrote `answer.md` directly, resume with `cd <job cwd> && claude --resume
     <session_id> --bg "Read <R>/jobs/<job>/answer.md and continue from handoff.md."` (same never-resume-running rule).
     If resume fails or exit 3, relaunch fresh with `orchestrator-launch --reason answer` using the Resume prompt. Re-arm the loop if
     it was paused for this answer.
   - **Merge requests** (`state == blocked`, step `merge <job> <sha>`) are not a human decision, and nobody adds a
     review label: the orchestrator merges as soon as the job's verification passes. Check that `<sha>` is the tip of
     `orchestrator/<slug>/<job>` (or the PR head), and that verification passed **on that sha**: the verifier PASS
     (Verify = V), or for an S job CI green on the head plus `$S/orchestrator-writeset <repo> <default-branch> <sha>
     <card write globs>` = `ok`. When the job has a PR, CI must be green on its head (the watcher's `ci <job> <pr>
     pass`); merge through the repo's merge command when it has one (it re-checks CI and the verifier status), else
     `git -C <repo> merge --ff-only <sha>` in a clean default-branch checkout. Record it with
     `$S/orchestrator-set-status $R <job> blocked "merge <job> <sha>" --field merged_sha=<sha> --field
     merged_repo=<repo> --no-notify` (orchestrator-cleanup checks it), Log it, resume the session with `Merged <sha>
     into <branch>; continue from handoff.md.`, and **launch the dependents it unblocks in this same tick** (step 5).
     A dirty checkout, a non-fast-forward, red CI or a refused merge command is a normal block (above).
   - **CI is the orchestrator's wait.** When a job reports a PR (handoff.md or its step text), record it once:
     `$S/orchestrator-set-status $R <job> <same state> "<same step>" --field pr=<N> --field pr_repo=<owner/repo>
     --no-notify`. The watcher then emits `ci <job> <N> pass|fail` when CI finishes on that PR. No session waits on CI:
     a `fail` resumes the implementer (`orchestrator-answer --from orchestrator`) with the failing check names and
     `gh run view --log-failed` pointer.

3. **Context: planned handoff and compaction.** Workers (planner/implementer/verifier) launch with
   `--autocompact <compact_at>` (workers' value in PLAN.md `## Settings`, default 300k), which is only a safety net. The
   orchestrator launches with 200k. `handoff_at` (240k) comes from `## Settings`. Every session has the SessionStart
   `compact` hook (`orchestrator-recontext`), which re-injects the run context after a compaction. Slash commands sent
   by SendMessage arrive as plain text and never run, so the orchestrator never sends `/compact`.
   - **Planned handoff.** Trigger: a worker's `ctx_tokens > handoff_at` and no `handoff_sent` Logged for this session
     yet. Send by role:
     - implementer/verifier: SendMessage `Planned handoff: finish your current step (don't start a new one), bring
       handoff.md (verifier: verify-report.md / plan-review.md) fully up to date per your protocol, run
       orchestrator-set-status with the current step, then end your turn. A fresh session will continue.`
     - planner: SendMessage `Planned handoff: stop exploring and call ExitPlanMode now with the plan so far, plus a
       "## Remaining exploration" section listing what is still unexplored and what you found so far.`
     - Log `handoff_sent <job>` (with the session name).
   - **After the handoff is sent:** wait until the session is idle (a planner: `plan: ready`), at most 2 ticks; past
     that, stop it anyway and Log `handoff_timeout <job>`. Then:
     - implementer/verifier: `claude stop <id>`, then relaunch with `orchestrator-launch --reason handoff` for the
       same status id (`<job>`, `V-<job>`, `PV-<job>`; `-r<n>` naming is automatic) and the role's continue prompt:
       Resume (fresh session), Continue (verifier).
     - planner: `$S/orchestrator-plan $R <job>`, then `mv $R/jobs/<job>/plan.md $R/jobs/<job>/plan-draft.md` (a draft
       is never plan.md and never sets `plan_ready`), `claude stop <id>`, and relaunch `P-<job>` with `--plan --reason
       handoff` and Continue (planner). If it never reached `ready` (timeout), relaunch with Continue (planner) when
       an earlier `plan-draft.md` exists, otherwise with Launch (planner).
     - The slot carries over: a handoff relaunch does not count as a new launch against the cap. Log `handoff_relaunch
       <job> <new name>`.
     - **Oversized card.** On a status id's **2nd** handoff relaunch (two `reason: handoff` entries in its
       `sessions[]`), Log `oversized <job>` and add it to Open items in `ORCHESTRATOR.md` (REPORT.md lists it for the
       next planning round). The card was sized past the ~180k new-context budget (SKILL.md Right-size); the run does
       not re-split it and the job continues.
     - Once the new session is live in `orchestrator-status`, `claude rm <old id>` the stopped predecessor (its state
       is in handoff.md / verify-report.md / plan-review.md / plan-draft.md). Never pass `--discard-unpushed` or
       `--force-remove-worktree`; if `rm` refuses, leave it stopped (the cleanup sweep, step 6, retries it). Log
       `cleanup <old name>`.
   - **Fallback, unplanned.** Any of: `ctx_tokens > compact_at` and still growing over two ticks (compaction is not
     firing); after a compaction the session redoes steps listed as Done, contradicts a recorded decision, or works
     outside its card; compaction errors in the logs; a planned handoff that hasn't reached idle after 2 ticks. Then
     `claude stop <id>` and relaunch through the planned-handoff path above (`--reason handoff`; Log the reason).
   - **Compaction happened** (`ctx_tokens` dropped well below the previous tick's value without a handoff relaunch;
     the 300k safety net fired): next tick, read `claude logs <name>` tail. It should show the session re-reading its
     protocol, card and handoff.md before acting; otherwise take the fallback.
   - **This session (row `orchestrator`).** Its own auto-compaction fires at 200k. Before it does, all state must be on
     disk: at the end of every tick the Resume pointer in `ORCHESTRATOR.md` is current, and every decision made this
     tick (and why) is in the Log. After a compaction, the hook tells this session what to re-read (SKILL.md Run mode,
     this file, `ORCHESTRATOR.md`, `PLAN.md`); do that before anything else, then confirm the loop with CronList and
     re-arm it if it's missing (unless the run is finished or paused for the user).

4. **Stalls.** `state == running` and `age_min > 10`: SendMessage asking for a status update. `> 25`: read
   `claude logs <name>`; nudge, restart from handoff (planned handoff path, step 3, `--reason handoff`), or block and
   ask the user. Same failure twice → block. Session `absent` but state is `running`: it died (`absent` with state
   `done` was removed by the cleanup sweep and is normal). Relaunch from handoff once (`orchestrator-launch --reason
   death`); second death → block.

5. **Gates and dispatch.** Every launch takes its role's model/effort from PLAN.md `## Settings` (orchestrator,
   planner, implementer, verifier), never a hard-coded value.
   - `ready_for_verify` → by tier. **M/L** (Verify = V): enqueue verifier `V-<job>` (verifiers jump the queue); a
     launch after an earlier FAIL is a re-verify: `orchestrator-launch --reason reverify`. **S**: no verifier session;
     run `orchestrator-writeset` on the head, wait for the watcher's `ci` line on its PR, then set `verify_pass`
     (`--no-notify`) or resume the implementer with the stray paths / failing checks.
   - Verifier finished: read `jobs/<job>/verify-report.md`. PASS (with or without non-blocking follow-ups) → set job
     `verify_pass` (`--no-notify`), copy its Follow-ups into `ORCHESTRATOR.md` Open items (REPORT.md lists them; they
     never go back to the implementer), and resume the implementer with "Verify passed; continue with the gated
     step." FAIL (blocking findings only, VERIFIER.md) → `$S/orchestrator-answer --from orchestrator $R <job> "Verify
     failed; read <R>/jobs/<job>/verify-report.md, fix the blocking findings, self-review, then set ready_for_verify
     again."` This resumes the same implementer session with its context warm; relaunch fresh from handoff.md only on
     exit 3. Third FAIL → block and ask the user.
   - `done` / `failed` → free the slot; `failed` means block-and-ask unless the plan says otherwise.
     Its sessions are removed by the cleanup sweep (step 6) once its merge has landed.
   - **Inline-plan jobs** (tier M, `Plan first` = `inline`) launch an implementer with Launch (implementer, inline
     plan). It writes `jobs/<job>/plan.md` with the Job plan sections and sets `plan_ready` (an event). Run the plan
     check (3. below) at once: PASS → `$S/orchestrator-answer --from orchestrator $R <job> "Plan check passed;
     implement jobs/<job>/plan.md."` (job `plan_approved`, same warm session); FAIL → the same command with "Plan
     check failed; revise per <R>/jobs/<job>/plan-check.md and set plan_ready again." Second FAIL → block. For the
     parallel-safety test the job's write set is its card's until plan.md exists, then plan.md's.
   - **Planner jobs** (tier L, `Plan first` = `yes` or `yes+review`) go queued → `planning` → `plan_ready` →
     `plan_approved` → implementer. A `yes*` implementer launches only from an approved `jobs/<job>/plan.md`.
     1. **Launch planner** when launchable conditions 1–3 and 5 hold (condition 4 is skipped: the planner is
        read-only). It counts toward the session cap. `$S/orchestrator-launch --plan $R P-<job> <cwd> <planner model>
        <planner effort> "<Launch (planner)>" <compact_at>`, then set the job `planning`.
     2. **Each live planner, every tick** (a `session P-<job> … waiting waiting_for=…ExitPlanMode…` line from the
        watcher means it is ready now: handle it in this tick, never the next): read its `plan` field in
        orchestrator-status.
        - `ready` with a `handoff_sent` Logged for this planner session: take the plan-draft path in step 3 instead.
        - `ready`: run `$S/orchestrator-plan $R <job>` (writes `jobs/<job>/plan.md`), then `claude stop <id>`.
          Stopping rejects the plan; the orchestrator never approves ExitPlanMode. Set `P-<job> done "plan written"`
          and the job `plan_ready`.
        - `asking`: the planner asked despite the prompt. Handle it as a blocked job (step 2) with the question
          `orchestrator-plan` printed. After the answer is in `jobs/<job>/answer.md`, resume it in plan mode:
          `cd <cwd> && claude --resume <session_id> --bg --permission-mode plan "Read <R>/jobs/<job>/answer.md, finish
          the plan and call ExitPlanMode."`
        - A permission prompt other than ExitPlanMode is a normal step 2 block.
     3. **Plan check** (this session, read-only) on `plan_ready`. Check: every section in PLAN.md § Job plan sections
        is present; the plan's write set is a subset of the card's owned writes; no step takes a gated action the card
        does not authorize; every acceptance check is covered. Write `jobs/<job>/plan-check.md` (`PASS`/`FAIL` on the
        first line, one line per check). FAIL → relaunch the planner once (`P-<job>` gets `-r<n>`) with the
        Revise prompt and `--plan --reason revise`; a second FAIL blocks the job and asks the user.
     4. **Plan review** (L only, `yes+review`). The plan check folds into it: when the check's only failures are
        missing or vague sections, write them into plan-check.md as binding amendments for the implementer instead of
        a planner relaunch, and pass. Then enqueue verifier `PV-<job>` (jumps the queue, verifier model/effort,
        Launch (plan review) prompt). Read `jobs/<job>/plan-review.md`: PASS → job `plan_approved`; a FAIL whose
        fixes are amendments the implementer can follow → append them to plan.md under `## Binding amendments` and
        set `plan_approved`; a FAIL that changes the approach → relaunch the planner with the Revise prompt (`--plan
        --reason revise`), then check and review again; a second FAIL blocks the job.
        `yes`: a passed check sets `plan_approved` directly.
   - **Launchable job** = all of:
     1. Every dependency is `done` (and `verify_pass` where its card requires verification), or it is `verify_pass`
        and not merged yet, the graph marks the edge pipelined, and the two write sets are disjoint (plan.md / card
        plus the dependency's actual write set in handoff.md). A pipelined launch adds to the Launch prompt: `Your
        dependency <dep> is verified at <sha> but not merged: branch off <sha>; when told it merged, rebase onto the
        default branch, re-run your checks, then continue.` When the dependency merges, resume the dependent with
        `orchestrator-answer --from orchestrator` ("<dep> merged as <sha>; rebase now"). Its merge request is refused
        until every dependency is merged. A dependency whose verify is later invalidated (new push, FAIL) holds the
        dependent: stop it and resume it after the dependency passes again.
     2. Its stage is open: every earlier stage is done and verified, including its integration job.
     3. Not held by a pending decision (step 2).
     4. Parallel-safety test (SKILL.md) passes against every live session. For a plan-first candidate the write set is
        the **Write set** in its plan.md; otherwise its card. For each live job use the union of its plan write set
        (if any) and the *actual* write set in its handoff.md. A live job that grew its write set into this job's area
        blocks it. A conflict with a live session means wait; it is not a plan defect.
     5. Its gate is cleared, and for a plan-first job its state is `plan_approved`.
   - Fill free slots (live sessions < cap) in queue order with launchable jobs only:
     `$S/orchestrator-launch $R <job> <cwd> <implementer model> <implementer effort> "<Launch prompt>" <compact_at>`
     (an S-tier job uses the `s-tier` model/effort from `## Settings`)
     with Launch (implementer from plan) for planner jobs (L), Launch (implementer, inline plan) for M, and Launch
     (implementer) for S. Verifiers use the
     verifier model/effort. If no job is launchable, leave the slot empty. Never relax a condition to keep slots busy.
   - If nothing is live, nothing is launchable, and decisions are pending: notify the user and pause the loop instead
     of ticking on.
   - `orchestrator-launch` fails with "Workspace not trusted" → block that job and ask the user to run `claude` once in
     that cwd and accept the trust prompt (only they can). Other launch failures: retry once next tick, then block.
   - Human-gate jobs (drafts for review): when the job reaches its gate, notify the user as in step 2.

6. **Cleanup sweep** (every tick, after dispatch). `$S/orchestrator-cleanup $R --all` stops and removes every
   session whose status id is `done` and whose state is already in files, so live processes track active work and
   Agent View stays short on long runs:

   | Status id | Removed once it is `done` | Its state lives in |
   |---|---|---|
   | planner `P-<job>` | `done "plan written"` (step 5, plan-first 2) | `plan.md` / `plan-draft.md` |
   | plan review `PV-<job>` | after plan-review.md | `plan-review.md` |
   | verifier `V-<job>` | after verify-report.md and the job's verify_pass/verify_fail | `verify-report.md` |
   | implementer `<job>` | job `done` and a recorded `merged_sha` on the default branch | `handoff.md`, the repo |

   Revise and re-verify relaunches read those files, never an old session; `orchestrator-launch` sets a relaunched
   `done` id back to `running`, so the sweep leaves the new session alone. Log only `removed`/`kept` lines. A `refuse`
   line (a session still busy or waiting, a merge not landed yet) is retried next tick. `kept <name>: …` (exit 4:
   `claude rm` refused over unpushed commits or a dirty worktree) → Open items in `ORCHESTRATOR.md`; never force it.
   `failed` and `blocked` ids are never swept; they only get `claude stop`.

7. **Record.** Append one line per state change or decision (with its reason) to the Log in `ORCHESTRATOR.md`; update
   Slots/Queue/Gates/Pending decisions; rewrite the Resume pointer (current stage; live sessions with ids; pending
   decisions; last decision + why; next intended action). At each stage boundary post a short status report
   (done / running / blocked / next).

8. **Completion check.** All jobs `done`, e2e verify PASS, no pending decisions → Finish (SKILL.md Run mode step 4).

## Prompts
- **Launch (implementer):** `Read <R>/IMPLEMENTER.md, then your job card <job> in <R>/PLAN.md. Your job id is <job>, run dir <R>.`
- **Launch (implementer, inline plan):** `Read <R>/IMPLEMENTER.md (Inline plan), then your job card <job> in <R>/PLAN.md. Your job id is <job>, run dir <R>. Plan first: write <R>/jobs/<job>/plan.md, set plan_ready and end your turn; implement only after the orchestrator's plan check passes.`
- **Launch (planner):** `Background run, nobody will answer: do not call AskUserQuestion; record unknowns under Open questions. Read <R>/TASK.md and your card <job> in <R>/PLAN.md. Explore read-only, then write the plan with the required sections in <R>/PLAN.md § Job plan sections and call ExitPlanMode. Your job id is P-<job>, run dir <R>.`
- **Revise (planner relaunch):** the Launch (planner) prompt plus `A previous plan was rejected: revise per <R>/jobs/<job>/plan-check.md (and plan-review.md if present); the previous plan is <R>/jobs/<job>/plan.md.`
- **Launch (plan review):** `Read <R>/VERIFIER.md, section Plan review. Review the plan <R>/jobs/<job>/plan.md for job <job> per its card in <R>/PLAN.md. Your job id is PV-<job>, run dir <R>.`
- **Launch (implementer from plan):** `Read <R>/IMPLEMENTER.md, your card <job> in <R>/PLAN.md and your approved plan <R>/jobs/<job>/plan.md. Implement the plan. Your job id is <job>, run dir <R>.`
- **Launch (verifier):** `Read <R>/VERIFIER.md. Verify job <job> per its card in <R>/PLAN.md. Your job id is V-<job>, run dir <R>.`
- **Resume (fresh session):** `Read <R>/IMPLEMENTER.md, your job card <job> in <R>/PLAN.md, the plan <R>/jobs/<job>/plan.md (when it exists), and <R>/jobs/<job>/handoff.md. You are continuing a job a previous session started; trust handoff.md and the repo state, re-check before redoing any step.`
- **Continue (verifier):** the Launch (verifier) or Launch (plan review) prompt plus `A previous session started this review; continue with the checks not yet recorded in <verify-report.md|plan-review.md>.`
- **Continue (planner):** the Launch (planner) prompt plus `A previous planner ran out of context; its draft is <R>/jobs/<job>/plan-draft.md. Keep its findings, explore only what is under Remaining exploration, and drop that section from the final plan.`

## Notes
- Context tokens = `input_tokens + cache_read_input_tokens + cache_creation_input_tokens` of the session's last
  assistant message (`ctx_tokens`; orchestrator-status computes it from the transcript with `orchestrator-ctx`).
  `ctx_peak` is the session's maximum, compactions included (a compaction's `preTokens`); `compactions` counts them;
  `relaunches` = launches − 1 of the status id.
- Every tick's orchestrator-status records each live session's numbers in `jobs/<id>/context.json` (one entry per
  session name, with its launch `reason`); orchestrator-cleanup records the final numbers right before `claude rm`.
  The file outlives the sessions and feeds `orchestrator-status <run-dir> --context` (REPORT.md "Context usage"), the
  data for tuning `handoff_at` and card sizing.
- Sessions launched outside `orchestrator-launch` lack the 300k safety net and the hook; relaunch them through it.
- Keep your own output terse; anything worth keeping goes into `ORCHESTRATOR.md`, not the conversation.
