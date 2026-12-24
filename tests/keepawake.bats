#!/usr/bin/env bats
# keepawake.bats — on/off/status, refusals, warnings, timed end and alerts, against fake launchctl, caffeinate, pmset,
# ioreg, defaults, tmux and curl. State of the fake Mac: files in $M (locked, lid, battery, updates, down, away).

setup() {
  [ "$(uname)" = Darwin ] || skip "Mac only"
  REPO="$BATS_TEST_DIRNAME/.."
  KA="$REPO/bin/keepawake"
  export HOME="$BATS_TEST_TMPDIR/home" M="$BATS_TEST_TMPDIR/mac" CALLS="$BATS_TEST_TMPDIR/calls"
  F="$BATS_TEST_TMPDIR/fake"; S="$HOME/.local/state/keepawake"
  mkdir -p "$HOME/.local/bin" "$HOME/.config/agent-push" "$M" "$F"; : > "$CALLS"
  ln -s "$REPO/bin/agent-env" "$HOME/.local/bin/agent-env"
  TOPIC=0123456789abcdef0123456789abcdef; echo "$TOPIC" > "$HOME/.config/agent-push/topic"
  export CC_ORCH_CONFIG="$BATS_TEST_TMPDIR/config" NVM_DIR="$BATS_TEST_TMPDIR/no-nvm"
  printf 'AGENT_HOST=mac\nAGENTS_ROOT=%s\nREPOS_FILE=%s\n' "$HOME/code" "$BATS_TEST_TMPDIR/repos.txt" > "$CC_ORCH_CONFIG"
  printf '# comment\na\n  b   # trailing\n' > "$BATS_TEST_TMPDIR/repos.txt"

  fake launchctl <<'X'
case $1 in
  print) [ -e "$M/job" ] || exit 113; echo "	state = running" ;;
  bootstrap) [ -e "$M/refuse" ] && exit 5
             cp "$3" "$M/job"; echo 4242 > "$HOME/.local/state/keepawake/caffeinate.pid" ;;
  bootout) rm "$M/job" ;;
esac
X
  fake pmset <<'X'
case "$*" in
  "-g batt") if [ -e "$M/battery" ]; then echo "Now drawing from 'Battery Power'"; else echo "Now drawing from 'AC Power'"; fi ;;
  "-g assertions") echo "   pid 7(caffeinate): [0x1] 00:00:01 PreventUserIdleSystemSleep named: other"
    [ -e "$M/no-display" ] || echo "   pid 4242(caffeinate): [0x2] 00:00:01 PreventUserIdleDisplaySleep named: x"
    echo "   pid 4242(caffeinate): [0x3] 00:00:01 PreventUserIdleSystemSleep named: x" ;;
esac
X
  fake ioreg <<'X'
case "$*" in
  *AppleClamshellState*) [ -e "$M/lid" ] && v=Yes || v=No; echo "  | \"AppleClamshellState\" = $v" ;;
  *) [ -e "$M/locked" ] && echo '"IOConsoleUsers" = ({"CGSSessionScreenIsLocked"=Yes})'; exit 0 ;;
esac
X
  fake defaults <<'X'
[ -e "$M/updates" ] && echo 1 || echo 0
X
  fake tmux <<'X'
echo idle; echo a; [ -e "$M/down" ] || echo b
X
  fake curl <<'X'
[ ! -e "$M/offline" ]
X
  fake present <<'X'
[ ! -e "$M/away" ]
X
  fake router <<'X'
[ ! -e "$M/router-bad" ]
X
  fake caffeinate <<'X'
exec sleep 30
X
  export KEEPAWAKE_LAUNCHCTL="$F/launchctl" KEEPAWAKE_PMSET="$F/pmset" KEEPAWAKE_IOREG="$F/ioreg" \
    KEEPAWAKE_DEFAULTS="$F/defaults" KEEPAWAKE_TMUX="$F/tmux" KEEPAWAKE_CURL="$F/curl" KEEPAWAKE_PRESENT="$F/present" \
    KEEPAWAKE_ROUTER="$F/router" KEEPAWAKE_CAFFEINATE="$F/caffeinate" KEEPAWAKE_INTERVAL=1
}

fake() { { printf '#!/bin/bash\necho "%s $*" >> "$CALLS"\n' "$1"; cat; } > "$F/$1"; chmod +x "$F/$1"; }
calls() { grep -c "^$1" "$CALLS" || true; }
hold() { "$KA" _hold "$(( $(date +%s) + $1 ))" 3>&-; }

@test "on, status, off" {
  run "$KA" on
  [ "$status" -eq 0 ] && [ "$output" = "keepawake is ON until you run 'keepawake off'" ] || { echo "$output"; return 1; }
  plutil -lint "$M/job"
  [ "$(plutil -extract ProgramArguments.2 raw "$M/job")" = _hold ]
  [ "$(plutil -extract ProgramArguments raw "$M/job")" = 3 ]
  [ "$(plutil -extract KeepAlive.SuccessfulExit raw "$M/job")" = false ]
  run "$KA" status
  [ "$status" -eq 0 ] && [[ "$output" == "keepawake is ON: "*"until you run 'keepawake off'"* && "$output" != *$'\n!'* ]] || { echo "$output"; return 1; }
  run "$KA" off
  [ "$status" -eq 0 ] && [[ "$output" == "keepawake is OFF: "* ]] || return 1
  [ ! -e "$M/job" ] && [ ! -e "$S/cc-orchestrator.keepawake.plist" ] || return 1
  run "$KA" status
  [ "$status" -eq 1 ] && [[ "$output" == "keepawake is OFF: the Mac sleeps"* ]] || return 1
  run "$KA" off
  [ "$status" -eq 0 ] && [ "$output" = "keepawake is OFF (it was already off)" ] || return 1
}

@test "on again replaces the hold; hours become an end time" {
  "$KA" on
  run "$KA" on 0.5
  [ "$status" -eq 0 ] && [[ "$output" == "keepawake is ON until "* ]] || { echo "$output"; return 1; }
  [ "$(calls 'launchctl bootout')" -eq 1 ] && [ "$(calls 'launchctl bootstrap')" -eq 2 ] || return 1
  end=$(plutil -extract ProgramArguments.3 raw "$M/job"); left=$((end - $(date +%s)))
  [ "$left" -gt 1780 ] && [ "$left" -le 1800 ] || return 1
}

@test "status after a timed end or a crash says OFF first, and why" {
  "$KA" on 1; rm "$M/job"
  printf 'since=1000\nuntil=2000\n' > "$S/state"
  run "$KA" status
  [ "$status" -eq 1 ] && [[ "${lines[0]}" == "keepawake is OFF: the time you set ended "* ]] || { echo "$output"; return 1; }
  "$KA" on; touch "$M/no-display"
  run "$KA" status
  [ "$status" -eq 1 ] && [[ "${lines[0]}" == "keepawake is OFF: it stopped unexpectedly"* ]] || { echo "$output"; return 1; }
}

@test "bad hours are refused before anything changes" {
  for h in 0 -1 abc 1h 0.0001 ''; do
    run "$KA" on "$h"
    [ "$status" -eq 2 ] || { echo "accepted '$h'"; return 1; }
  done
  [ "$(calls 'launchctl bootstrap')" -eq 0 ]
}

@test "on refuses a locked screen or a closed lid and keeps the current hold" {
  "$KA" on
  touch "$M/locked"; run "$KA" on
  [ "$status" -eq 1 ] && [[ "$output" == *"screen is locked"* ]] || return 1
  rm "$M/locked"; touch "$M/lid"; run "$KA" on
  [ "$status" -eq 1 ] && [[ "$output" == *"lid is closed"* ]] || return 1
  [ -e "$M/job" ] && [ "$(calls 'launchctl bootout')" -eq 0 ] || return 1
}

@test "on warns and continues; status marks the same problems" {
  touch "$M/battery" "$M/updates" "$M/down" "$M/router-bad"
  run "$KA" on
  [ "$status" -eq 0 ] || { echo "$output"; return 1; }
  [[ "$output" == *"! on battery"*"! automatic macOS updates"*"! phone servers not running: b "*"! mac-control-router doctor"* ]] || { echo "$output"; return 1; }
  run "$KA" status
  [ "$status" -eq 1 ] && [[ "$output" == "keepawake is ON: "*"! Power"*"! macOS updates"*"! Phone access   not running: b"* ]] || { echo "$output"; return 1; }
}

@test "on fails and leaves no job when the hold is not complete" {
  touch "$M/no-display"
  run "$KA" on
  [ "$status" -eq 1 ] && [[ "$output" == *"FAILED"* ]] || { echo "$output"; return 1; }
  [ ! -e "$M/job" ]
  rm "$M/no-display"; touch "$M/refuse"
  run "$KA" on
  [ "$status" -eq 1 ] && [[ "$output" == *"FAILED"* ]] || return 1
}

@test "holder: a timed hold ends by itself with exit 0 (launchd does not restart it)" {
  run hold 5
  [ "$status" -eq 0 ] && [[ "$output" == *"ended"* ]] || { echo "$output"; return 1; }
  grep -q '^caffeinate -di -w [0-9]' "$CALLS"
  if kill -0 "$(cat "$S/caffeinate.pid")" 2>/dev/null; then return 1; fi
}

@test "holder: exits non-zero when caffeinate dies (launchd restarts it)" {
  printf '#!/bin/sh\nexit 0\n' > "$F/caffeinate"
  run hold 20
  [ "$status" -eq 1 ] && [[ "$output" == *"caffeinate died"* ]] || { echo "$output"; return 1; }
}

@test "alerts: one push per problem, topic never in argv or output" {
  touch "$M/locked" "$M/battery" "$M/away"
  run hold 5
  [ "$(calls curl)" -eq 2 ] || { cat "$CALLS"; return 1; }
  grep -q '^curl .*is locked' "$CALLS"
  grep -q '^curl .*on battery' "$CALLS"
  if grep -q "$TOPIC" "$CALLS"; then return 1; fi
  [[ "$output" != *"$TOPIC"* ]]
}

@test "alerts: battery is silent while you're at the Mac, and re-arms after it clears" {
  touch "$M/battery"
  run hold 5
  [ "$(calls curl)" -eq 0 ]
  touch "$M/away"; run hold 5
  [ "$(calls curl)" -eq 1 ]
  rm "$M/battery"; run hold 5
  touch "$M/battery"; run hold 5
  [ "$(calls curl)" -eq 2 ]
}

@test "alerts: a failed push is retried" {
  touch "$M/locked" "$M/offline"
  run hold 5
  [[ "$output" == *"push FAILED"* ]]
  rm "$M/offline"; run hold 5
  [[ "$output" == *"alert: lock"* && "$output" != *FAILED* ]] || return 1
}

@test "no system setting is written" {
  touch "$M/battery" "$M/locked"; run hold 5; rm "$M/locked"
  "$KA" on; "$KA" status || true; "$KA" off
  if grep -E '^defaults ' "$CALLS" | grep -vq '^defaults read '; then return 1; fi
  if grep -E '^pmset ' "$CALLS" | grep -vq '^pmset -g '; then return 1; fi
  if grep -nE 'sudo |defaults.* write|pmset -[abc] ' "$KA"; then return 1; fi
}
