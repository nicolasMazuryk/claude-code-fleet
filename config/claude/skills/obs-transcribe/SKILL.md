---
name: obs-transcribe
description: Transcribe OBS meeting recordings (~/Movies/OBS Recordings) into speaker-labelled Markdown, fully local on the Mac (FluidAudio diarization; ASR auto-routed by language: Parakeet for English, Whisper large-v3 for Ukrainian/Russian/mixed). Use when the user asks to transcribe a meeting, call, interview or recording, mentions an OBS recording, or wants who-said-what, a summary or action items from a recorded meeting.
---

# obs-transcribe

Mac-only (MLX + CoreML); it does not run on cloud.

## Run
```bash
S=~/.claude/skills/obs-transcribe/scripts
$S/transcribe.py                       # newest recording
$S/transcribe.py "$HOME/Movies/OBS Recordings/x.mp4" [more files]
$S/transcribe.py --all-new             # every recording with no transcript yet
$S/transcribe.py FILE --force          # regenerate
$S/transcribe.py FILE --speakers 3     # known total speaker count, including me
$S/transcribe.py FILE --engine whisper # or parakeet; skips language routing
$S/transcribe.py FILE --lang uk        # force one Whisper language for every chunk
```
- First use, or if `fluidaudiocli` is missing: `$S/setup.sh` (idempotent; builds FluidAudio at its latest release, warms models).
- Output: `~/Movies/OBS Recordings/transcripts/<name>.md`; the path is printed on stdout and progress on stderr.
- Existing transcripts are skipped unless `--force` is given.
- A 46-min meeting takes about 1–2 min. Run it with `run_in_background` for long or batch jobs.

## Auto-transcribe (launchd)
`~/Library/LaunchAgents/com.nicolas.obs-transcribe.plist` runs `transcribe.py --all-new --since 2026-11-03T16:06:52 --wait-busy --notify`. It fires when the recordings dir changes, and every 15 min as a fallback (OBS `hybrid_mp4` doesn't change the dir when a recording stops).
- `--wait-busy` waits while OBS still has the file open. `--since` keeps the pre-install backlog out; run `--all-new` by hand to process that.
- Log: `~/Library/Logs/obs-transcribe.log`. Status: `launchctl print gui/$(id -u)/com.nicolas.obs-transcribe`.
- Disable: `launchctl bootout gui/$(id -u)/com.nicolas.obs-transcribe`. Re-enable: `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.nicolas.obs-transcribe.plist`.

## Engine routing
1. Diarization runs first. Its speech segments become chunks of 28 s or less that break at speaker changes, so Whisper never sees silence.
2. Whisper large-v3 identifies the language of 16 sampled chunks, choosing only among `--langs` (default `en,uk,ru`).
3. If English is 90% or more of the sampled speech, **Parakeet** (`parakeet-tdt-0.6b-v3`) transcribes the whole recording. Otherwise **Whisper large-v3** (`mlx-community/whisper-large-v3-mlx`) does, with the language detected per chunk, so meetings that switch between UK and RU come out in the right script.
- The header's `ASR` and `Mode` lines record the engine, the routing reason and the language shares.
- Speed: Parakeet takes about 1–2 min per 46-min meeting. Whisper is several times slower (see the log), so use `run_in_background`.

## How it labels speakers
OBS tracks: a:0 Mix, a:1 System Audio (remote side), a:2 Mic.
- **Mic track active** (mean > −60 dB): Mic words → `Me`; System Audio is diarized → `Speaker 1..N`.
- **Mic track silent** (older recordings): the Mix is diarized → `Speaker 1..N`, and I am one of them.
- Each word goes to the diarization segment it overlaps most. Consecutive words from one speaker form a turn: `**[HH:MM:SS] Speaker 1:** text`. Long turns break into new timestamped paragraphs at pauses over 2 s, or after about 60 s at a sentence end.
- If the Mic is silent and System Audio is as loud as the Mix, only the remote side was recorded, so 1 speaker is the expected result. Tell the user their own voice is missing (OBS Mic source misconfigured).

## After transcribing
1. Read the transcript. Infer real names from context (introductions, "thanks, Alex", who is asking or answering). In Mix mode, find which `Speaker N` is the user (Nicolas).
2. If the evidence is clear, rename the labels in the file. Replace the whole token, e.g. `**[` … `] Speaker 2:**` → `] Alex:**`, and update the header's `Speakers` line. If a mapping is uncertain, keep it and note it.
3. When asked, append `## Summary` and `## Action items` sections, with owners and dates where they were stated.

## Limits
- Diarization can merge two similar voices or split one voice. `--speakers N` usually fixes it.
- If the Mic was recorded without headphones, remote speech can leak into it and show up twice (once as `Me`).
- Whisper gives one language per chunk. A language switch inside a sentence takes on the chunk's language.
- Whisper can hallucinate on noise or music. Known filler phrases ("Субтитры…", "Дякую за перегляд") and repetition loops are dropped, but rare ones remain.
