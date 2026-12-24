# Troubleshooting

| Symptom | Check / fix |
|---|---|
| `ssh cloud` hangs / denied | Before Phase 3 there is no `Host cloud` entry: use `ssh agent@cloud`. Does `tailscale status` on the Mac show `cloud`? Does the policy ssh rule have users `agent`,`ubuntu`? On the VM (break-glass `cd ~/code/oci-free-tier-platform && make ssh VM=cloud`): `tailscale status`, `grep -i tailscale /var/log/core-bootstrap.log`. See [tailscale](tailscale.md) |
| Cloud joined as `cloud-1` | A stale `cloud` machine exists (e.g. after `BACKUP=none`). Delete it in the admin console, rename the new one `cloud` |
| Exit node stopped working after a policy change | The policy lost `autogroup:internet:*` for members. Re-apply `config/tailscale/policy.hujson` |
| `mosh cloud` "Nothing received from server" | iptables rule on `tailscale0` for UDP 60000:61000 missing (oci bootstrap). `sudo iptables -S INPUT \| grep 60000` on cloud |
| `mosh cloud` hangs / "Nothing received" only from the Mac, after a `brew upgrade` | the Application Firewall rule is on the old Cellar path: `socketfilterfw --listapps \| grep -A1 mosh` vs `realpath /opt/homebrew/bin/mosh-client`; re-add ([mac-rebuild](mac-rebuild.md) step 2a) |
| `mosh` prints `Error: vector` (scripts, `!` shell, no TTY) | mosh-client needs a terminal size: `script -q /dev/null sh -c 'stty rows 40 cols 120; mosh cloud -- true'` |
| launchd-started tmux/claude can't read `~/Documents` ("Operation not permitted" in `/tmp/cc-orchestrator-start.log`) | Full Disk Access for `$(realpath /opt/homebrew/bin/tmux)` (phone logins: see the Moshi rows). The LaunchAgent must exec tmux, not a script in `~/Documents`: re-run `./install.sh mac` |
| Moshi `mac`: "Connection refused" / times out | Remote Login off (`mac-remote-access status`), the Mac asleep (on battery, or lid closed without a display; AC sleep should be `0`), or Tailscale off on the phone or Mac |
| Agents on the Mac stop, or app and screen work is denied, while you're away | `keepawake status`: the first line says ON or OFF, and every `!` line is a cause (on battery, lid closed, screen locked). Turn it on before leaving ([iphone-setup](iphone-setup.md) §D). A locked Mac can only be unlocked at the Mac |
| `keepawake is OFF: it FAILED to start` / `it stopped unexpectedly` | `tail ~/.local/state/keepawake/log`; `launchctl print gui/$(id -u)/cc-orchestrator.keepawake`; then `keepawake off; keepawake on` |
| Moshi `mac`: "Permission denied (publickey)" | the Moshi public key is not in `~/.ssh/authorized_keys` (`mac-remote-access status` lists fingerprints; `add-key`), or Remote Login "only these users" lacks `nicolas` (`AllowUsers nicolas` in the drop-in also requires it) |
| Moshi `mac`: ssh works, mosh "Nothing received from server" / `mosh-server: command not found` | mosh-server path in the host must be `/opt/homebrew/bin/mosh-server`; firewall rule on an old Cellar path after `brew upgrade mosh` → `mac-remote-access apply` |
| Phone shell on the Mac: `ls ~/Documents` "Operation not permitted" | expected without Full Disk Access for remote logins: use `am` (attaches to the LaunchAgent's tmux server, which has access) — [iphone-setup § Full Disk Access](iphone-setup.md#full-disk-access-for-remote-logins) |
| Tapping a push opens ntfy, not the session | expected for Agent View background sessions (not bridged, no session URL); only app-started/interactive sessions get `(with Click)` in `push.log` ([iphone-setup](iphone-setup.md) §C) |
| No `agents`/`rc` tmux sessions after login | `launchctl print gui/$(id -u)/cc-orchestrator.claude.agents`; `cat /tmp/cc-orchestrator-start.log`; start by hand: `cc-orchestrator-start` |
| `rc:<repo>` window shows `Enable Remote Control? (y/n)` | Not accepted yet, or the window started before the (global) acceptance: `jq .remoteDialogSeen ~/.claude.json`. `null` → `tmux attach -t rc:<repo>` → `y` → `Ctrl-b d`. `true` → `tmux kill-window -t rc:<repo> && rc-servers` |
| `am`/`ac` not found | new shell, or `. ~/.zshrc`; `~/.config/cc-orchestrator/zshrc.snippet` must be a regular file, not a link into `~/Documents` (phone shells get "operation not permitted"; `./install.sh mac` copies it). Over ssh, `ac` without the snippet runs macOS's `/usr/sbin/ac` (prints "total …") |
| `~/.local/bin/*` point into a deleted worktree | re-run `./install.sh mac` from `~/code/claude-code-fleet` (relinks bin/, rewrites `CC_ORCH_DIR`) |
| Agent can't find node/pnpm | started without `agent-env`. Dispatch via Agent View / app; on Mac check nvm default alias exists |
| Statusline shows errors / claude-hud half blank | `echo '{}' \| ~/.claude/statusline-combined.sh`; it needs `node` on PATH or an nvm version matching `~/.nvm/alias/default`; `npm i -g ccstatusline` under that node |
| No cloud sounds | `tail /tmp/agent-relay.log`. "skipped …: the Mac's hook changed": run `make sync`. "skipped …: N s old": the event arrived late (Mac asleep), by design. "connection to cloud ended" repeating: `ssh cloud true`. No "ran" line at all: does cloud queue? `ssh cloud 'tail -2 ~/.local/state/agent-events/events.jsonl'`. Relay not running: `launchctl print gui/$(id -u)/cc-orchestrator.claude.relay`; restart: `launchctl kickstart -k gui/$(id -u)/cc-orchestrator.claude.relay` |
| Relay runs old code / `Operation not permitted` in `/tmp/agent-relay.log` | the LaunchAgent must run the copy in `~/.local/libexec/cc-orchestrator/`, never a path in `~/Documents`: `./install.sh mac` (refreshes copies, restarts the relay) |
| `cc-sync-settings` relays < 4 | a sound hook changed; see [sync-settings](sync-settings.md) |
| Too many / no pushes | `tail ~/.local/state/agent-push/push.log` on the host that should (not) push: each hook decision is logged (`present: no push`, `background session: no push`, `pushed "done"`, `push … FAILED (curl)`). Presence: `agent-present; echo $?` on the Mac (0 = present); `grep presence /tmp/agent-relay.log`; cloud: `ls -l ~/.local/state/agent-events/mac-present` age < 45 s. Never print the topic into logs or chat |
| Repo missing in the Claude app | not in `config/<host>/repos.txt`, or server down: Mac `tmux list-windows -t rc`, cloud `systemctl status cc-rc@<repo>` |
| Cloud repo listed but no `cc-rc@<repo>` | `./install.sh cloud` prints `skip <repo>: workspace not trusted` (or `not cloned`): `ssh -t cloud 'repo-init <repo>'`, accept trust, `/exit` |
| `cc-rc@<repo>` log: `already served by a terminal claude remote-control on this device` | the folder's previous server is still registered server-side (~3–4 min after an unclean kill, e.g. legacy `tmux kill-server`). The unit retries every 30 s; it clears by itself. Make sure no `agent@<repo>` runs: `systemctl list-units "agent@*"` |
| `cc-rc@<repo>` log: `Workspace not trusted` | trust it: `ssh -t cloud 'cd /data/fleet/<repo> && claude'` → accept → `/exit`; then `ssh cloud rc-servers` |
| `ac` shows "Accessing workspace: /data/fleet … trust this folder?" | one-time Agent View trust: choose "Yes, I trust this folder" |
| `agent@<repo>` or `/usr/local/bin/fleet` back on cloud | an old oci bootstrap ran (`host-sync` from an old checkout). Update `~/code/oci-free-tier-platform` to main, `make host-sync VM=cloud`, then `./install.sh cloud` |
| `.env` missing in a new worktree | `.worktreeinclude` copies only files that are also **gitignored**: add `.env` to the repo's `.gitignore` |
| `rc:<repo>` shows `Trust /Users/nicolas/code/<repo>? [y/N]` | workspace not trusted yet: answer `y` there (or `repo-init <repo>` at a TTY) |
| "Workspace not trusted" | `repo-init <repo>` again (TTY) and accept |
| Remote Control disabled | needs claude.ai login; `ANTHROPIC_API_KEY`, custom `ANTHROPIC_BASE_URL` or `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC` turn it off |
| Disk filling | `du -sh /data/fleet/*/.claude/worktrees`, `df -h /data`; delete finished sessions (Ctrl+X twice) |

More: original spec §8 (`prompts/prompt.md`) and oci `docs/runbooks/troubleshooting.md` for VM-level issues.
