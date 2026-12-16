#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12,<3.14"
# dependencies = ["parakeet-mlx>=0.6", "mlx-whisper>=0.4.3"]
# ///
"""Transcribe OBS meeting recordings into speaker-labelled Markdown, fully local.

Tracks: a:0 Mix, a:1 System Audio (remote side), a:2 Mic (me).
Diarization: FluidAudio CLI offline mode (pyannote Community-1 + WeSpeaker + VBx, CoreML).
ASR, routed per recording by Whisper language ID on speech chunks:
  English (>= 90% of sampled speech) -> Parakeet TDT 0.6B v3 (parakeet-mlx)
  anything else                      -> Whisper large-v3 (mlx-whisper), language detected per chunk
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

REC_DIR = Path.home() / "Movies" / "OBS Recordings"
OUT_DIR = REC_DIR / "transcripts"
EXTS = {".mp4", ".mkv", ".mov"}
MODEL_ID = "mlx-community/parakeet-tdt-0.6b-v3"
WHISPER_ID = "mlx-community/whisper-large-v3-mlx"
LANGS = ("en", "uk", "ru")  # language-ID candidates (stops be/bg/pl confusions)
EN_SHARE = 0.9  # English share of sampled speech at/above which Parakeet is used
LID_SAMPLES = 16
LID_SURE_S, LID_SURE_P = 5.0, 0.8  # chunks shorter or less certain inherit a neighbour's language
CHUNK_MAX_S, CHUNK_JOIN_S, CHUNK_PAD_S, CHUNK_MIN_S = 28.0, 1.0, 0.2, 0.5
SR = 16000
CHUNK_S, OVERLAP_S = 120.0, 15.0
MIC_SILENT_DB = -60.0
ME = "Me"


@dataclass
class Word:
    start: float
    end: float
    text: str
    speaker: str = ""


def log(msg: str) -> None:
    print(f"[obs-transcribe] {msg}", file=sys.stderr, flush=True)


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, check=True, capture_output=True, text=True, **kw)


def fluidaudiocli() -> str:
    exe = shutil.which("fluidaudiocli") or str(Path.home() / ".local/bin/fluidaudiocli")
    if not Path(exe).exists():
        sys.exit("fluidaudiocli not found: run ~/.claude/skills/obs-transcribe/scripts/setup.sh")
    return exe


def probe(src: Path) -> tuple[int, float]:
    out = run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries",
               "stream=index:format=duration", "-of", "json", str(src)]).stdout
    d = json.loads(out)
    return len(d.get("streams", [])), float(d["format"]["duration"])


def extract(src: Path, tracks: list[int], tmp: Path) -> dict[int, Path]:
    """One ffmpeg pass -> 16 kHz mono PCM WAV per requested audio track."""
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(src)]
    outs = {}
    for t in tracks:
        p = tmp / f"a{t}.wav"
        cmd += ["-map", f"0:a:{t}", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(p)]
        outs[t] = p
    run(cmd)
    return outs


def mean_db(wav: Path) -> float:
    err = subprocess.run(["ffmpeg", "-nostdin", "-i", str(wav), "-af", "volumedetect", "-f", "null", "-"],
                         capture_output=True, text=True).stderr
    m = re.search(r"mean_volume:\s*(-?[\d.]+|-inf) dB", err)
    return float(m.group(1)) if m and m.group(1) != "-inf" else -200.0


@dataclass
class Chunk:
    start: float
    end: float
    lang: str = ""
    prob: float = 0.0

    @property
    def dur(self) -> float:
        return self.end - self.start


def load_audio(wav: Path):
    import wave
    import numpy as np
    with wave.open(str(wav)) as f:
        return np.frombuffer(f.readframes(f.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0


def quiet_point(audio, lo: float, hi: float) -> float:
    """Time of the quietest 100 ms window in [lo, hi] (cut point for long monologues)."""
    import numpy as np
    a, b = int(lo * SR), int(hi * SR)
    seg = audio[a:b]
    win = SR // 10
    if len(seg) < win * 2:
        return hi
    n = len(seg) // win
    rms = np.sqrt((seg[: n * win].reshape(n, win) ** 2).mean(axis=1))
    return lo + (int(rms.argmin()) + 0.5) * win / SR


def speech_chunks(segs: list[tuple[float, float, str]], audio) -> list[Chunk]:
    """Diarization segments -> non-overlapping speech chunks <= CHUNK_MAX_S, broken at speaker changes."""
    raw: list[list] = []  # [start, end, speaker]
    for s, e, spk in segs:
        if raw and e <= raw[-1][1]:
            continue  # contained in the previous chunk (overlapped speech)
        if raw and spk == raw[-1][2] and s - raw[-1][1] < CHUNK_JOIN_S:
            raw[-1][1] = e
        else:
            raw.append([max(s, raw[-1][1]) if raw else s, e, spk])
    out: list[Chunk] = []
    total = len(audio) / SR
    for s, e, _ in raw:
        while e - s > CHUNK_MAX_S:
            cut = quiet_point(audio, s + CHUNK_MAX_S - 8, s + CHUNK_MAX_S)
            out.append(Chunk(s, cut))
            s = cut
        out.append(Chunk(s, e))
    for i, c in enumerate(out):  # pad into the silence around each chunk, never into a neighbour
        lo = out[i - 1].end if i else 0.0
        hi = out[i + 1].start if i + 1 < len(out) else total
        c.start, c.end = max(lo, c.start - CHUNK_PAD_S), min(hi, c.end + CHUNK_PAD_S)
    return [c for c in out if c.dur >= CHUNK_MIN_S]


_whisper = None


def whisper_model():
    global _whisper
    if _whisper is None:
        import mlx.core as mx
        from mlx_whisper.transcribe import ModelHolder
        _whisper = ModelHolder.get_model(WHISPER_ID, mx.float16)
    return _whisper


def detect_langs(audio, chunks: list[Chunk], langs: tuple[str, ...], batch: int = 8) -> None:
    """Whisper language ID per chunk, restricted to `langs`; sets chunk.lang."""
    import mlx.core as mx
    from mlx_whisper.audio import N_FRAMES, N_SAMPLES, log_mel_spectrogram, pad_or_trim
    from mlx_whisper.decoding import detect_language
    model = whisper_model()
    todo = [c for c in chunks if not c.lang]
    for i in range(0, len(todo), batch):
        part = todo[i:i + batch]
        mels = [pad_or_trim(log_mel_spectrogram(pad_or_trim(mx.array(audio[int(c.start * SR):int(c.end * SR)]), N_SAMPLES),
                                                n_mels=model.dims.n_mels), N_FRAMES, axis=-2) for c in part]
        _, probs = detect_language(model, mx.stack(mels).astype(mx.float16))
        for c, p in zip(part, probs):
            c.lang = max(langs, key=lambda l: p.get(l, 0.0))
            c.prob = p.get(c.lang, 0.0) / (sum(p.get(l, 0.0) for l in langs) or 1.0)


def smooth_langs(chunks: list[Chunk]) -> None:
    """Short or uncertain chunks take the language of the nearest confident chunk.
    A wrong language makes Whisper translate (e.g. Ukrainian speech -> English text)."""
    sure = [c for c in chunks if c.dur >= LID_SURE_S and c.prob >= LID_SURE_P]
    if not sure:
        return
    for c in chunks:
        if c.dur < LID_SURE_S or c.prob < LID_SURE_P:
            mid = (c.start + c.end) / 2
            c.lang = min(sure, key=lambda s: abs((s.start + s.end) / 2 - mid)).lang


def lang_shares(chunks: list[Chunk]) -> dict[str, float]:
    tot: dict[str, float] = {}
    for c in chunks:
        tot[c.lang] = tot.get(c.lang, 0.0) + c.dur
    s = sum(tot.values()) or 1.0
    return dict(sorted(((k, v / s) for k, v in tot.items()), key=lambda kv: -kv[1]))


def fmt_shares(sh: dict[str, float]) -> str:
    return ", ".join(f"{k} {v:.0%}" for k, v in sh.items()) or "no speech"


def route(jobs: list["Job"], engine: str, lang: str | None, langs: tuple[str, ...]) -> tuple[str, str]:
    """Pick one engine for the recording. Returns (engine, reason)."""
    if engine != "auto":
        return engine, f"--engine {engine}"
    if lang:
        return ("parakeet" if lang == "en" else "whisper"), f"--lang {lang}"
    pool = [c for j in jobs for c in j.chunks]
    if not pool:
        return "parakeet", "no speech detected"
    step = max(1, len(pool) // LID_SAMPLES)
    sample = pool[::step][:LID_SAMPLES]
    for j in jobs:
        detect_langs(j.audio, [c for c in j.chunks if c in sample], langs)
    sh = lang_shares(sample)
    en = sh.get("en", 0.0)
    pick = "parakeet" if en >= EN_SHARE else "whisper"
    return pick, f"auto: English {en:.0%} {'>=' if en >= EN_SHARE else '<'} {EN_SHARE:.0%} -> {pick} (sample: {fmt_shares(sh)})"


HALLUCINATION = re.compile(
    r"субтитр|dimatorzok|продолжение следует|подписывайтесь|спасибо за просмотр|дякую за перегляд|"
    r"підписуйтесь|thanks for watching|amara\.org", re.I)


def asr_whisper(audio, chunks: list[Chunk], lang: str | None, langs: tuple[str, ...]) -> list[Word]:
    import mlx_whisper
    whisper_model()  # load once; transcribe() reuses ModelHolder's cache
    if lang:
        for c in chunks:
            c.lang = lang
    else:
        detect_langs(audio, chunks, langs)
        smooth_langs(chunks)
    words: list[Word] = []
    for c in chunks:
        res = mlx_whisper.transcribe(
            audio[int(c.start * SR):int(c.end * SR)], path_or_hf_repo=WHISPER_ID, language=c.lang,
            word_timestamps=True, condition_on_previous_text=False, temperature=(0.0, 0.2, 0.4),
            compression_ratio_threshold=2.4, logprob_threshold=-1.0, no_speech_threshold=0.6,
            hallucination_silence_threshold=2.0, verbose=None)
        for seg in res.get("segments", []):
            if seg.get("compression_ratio", 0) > 2.4 or (len(seg["text"]) < 80 and HALLUCINATION.search(seg["text"])):
                continue
            first = True
            for w in seg.get("words", []):
                t = w["word"].strip()
                if not t:
                    continue
                if not first and not w["word"][:1].isspace() and words:  # sub-word piece, e.g. "-hmm"
                    words[-1].text += t
                    words[-1].end = c.start + w["end"]
                    continue
                first = False
                if len(words) >= 4 and all(x.text.lower() == t.lower() for x in words[-4:]):
                    continue  # repetition loop
                words.append(Word(c.start + w["start"], c.start + w["end"], t))
    return words


_model = None


def asr_parakeet(wav: Path) -> list[Word]:
    global _model
    if _model is None:
        from parakeet_mlx import from_pretrained
        _model = from_pretrained(MODEL_ID)
    res = _model.transcribe(str(wav), chunk_duration=CHUNK_S, overlap_duration=OVERLAP_S)
    words: list[Word] = []
    for tok in res.tokens:
        end = tok.start + tok.duration
        if not words or tok.text.startswith(" ") or not tok.text.strip():
            if tok.text.strip():
                words.append(Word(tok.start, end, tok.text.strip()))
        else:
            words[-1].text += tok.text
            words[-1].end = end
    return words


def diarize(wav: Path, tmp: Path, speakers: int | None) -> list[tuple[float, float, str]]:
    out = tmp / f"{wav.stem}.diar.json"
    cmd = [fluidaudiocli(), "process", str(wav), "--mode", "offline", "--output", str(out)]
    if speakers:
        cmd += ["--num-speakers", str(speakers)]
    run(cmd)
    segs = json.loads(out.read_text()).get("segments", [])
    return sorted((s["startTimeSeconds"], s["endTimeSeconds"], str(s["speakerId"])) for s in segs)


def assign(words: list[Word], segs: list[tuple[float, float, str]]) -> None:
    """Each word -> segment with max overlap, else nearest segment. Labels renumbered by first appearance."""
    if not segs:
        for w in words:
            w.speaker = "Speaker 1"
        return
    i0 = 0
    for w in words:
        while i0 < len(segs) and segs[i0][1] < w.start - 30:
            i0 += 1  # segs sorted by start; skip ones far in the past
        best, best_ov, best_dist = None, 0.0, float("inf")
        for s, e, spk in segs[i0:]:
            if s > w.end + 30:
                break
            ov = min(e, w.end) - max(s, w.start)
            if ov > best_ov:
                best, best_ov = spk, ov
            elif best_ov <= 0:
                dist = max(s - w.end, w.start - e, 0)
                if dist < best_dist:
                    best, best_dist = spk, dist
        if best is None:  # word >30 s from any segment
            mid = (w.start + w.end) / 2
            best = min(segs, key=lambda x: min(abs(x[0] - mid), abs(x[1] - mid)))[2]
        w.speaker = best
    names: dict[str, str] = {}
    for w in words:
        w.speaker = names.setdefault(w.speaker, f"Speaker {len(names) + 1}")


PARA_GAP_S, PARA_MAX_S = 2.0, 60.0


def turns(words: list[Word]) -> list[tuple[float, str, str]]:
    """Same-speaker words form a turn; long turns break into timestamped paragraphs at pauses."""
    out: list[list] = []
    prev_end = 0.0
    for w in sorted(words, key=lambda w: w.start):
        same = out and out[-1][1] == w.speaker
        long_pause = w.start - prev_end > PARA_GAP_S and w.start - out[-1][0] > 10 if same else False
        if same and not long_pause and w.start - out[-1][0] < PARA_MAX_S:
            out[-1][2].append(w.text)
        elif same and w.start - out[-1][0] >= PARA_MAX_S and not out[-1][2][-1].endswith((".", "?", "!")) \
                and w.start - out[-1][0] < PARA_MAX_S * 1.5:
            out[-1][2].append(w.text)  # finish the sentence before breaking
        else:
            out.append([w.start, w.speaker, [w.text]])
        prev_end = max(prev_end, w.end)
    return [(s, spk, re.sub(r"\s+([,.!?;:])", r"\1", " ".join(t))) for s, spk, t in out]


def hms(t: float) -> str:
    t = int(t)
    return f"{t // 3600:02d}:{t % 3600 // 60:02d}:{t % 60:02d}"


def out_path(src: Path) -> Path:
    return OUT_DIR / f"{src.stem}.md"


@dataclass
class Job:
    """One track to transcribe: is_me -> every word is ME, else words get diarization labels."""
    wav: Path
    segs: list[tuple[float, float, str]]
    is_me: bool
    audio: object = None
    chunks: list[Chunk] | None = None


def transcribe(src: Path, speakers: int | None, engine: str = "auto", lang: str | None = None,
               langs: tuple[str, ...] = LANGS) -> Path:
    t0 = time.monotonic()
    n_tracks, duration = probe(src)
    if n_tracks == 0:
        raise RuntimeError("no audio tracks")
    with tempfile.TemporaryDirectory(prefix="obs-transcribe-") as td:
        tmp = Path(td)
        wavs = extract(src, list(range(min(n_tracks, 3))), tmp)
        mic_db = mean_db(wavs[2]) if n_tracks >= 3 else -200.0
        if mic_db > MIC_SILENT_DB:
            mode = f"Mic track active ({mic_db:.1f} dB): Mic = {ME}, System Audio diarized"
            remote_n = speakers - 1 if speakers and speakers > 1 else None
            jobs = [Job(wavs[2], diarize(wavs[2], tmp, None), True),  # Mic segments = VAD only
                    Job(wavs[1], diarize(wavs[1], tmp, remote_n), False)]
        else:
            mode = f"Mic track silent ({mic_db:.1f} dB): Mix diarized"
            jobs = [Job(wavs[0], diarize(wavs[0], tmp, speakers), False)]
        log(mode)
        for j in jobs:
            j.audio = load_audio(j.wav)
            j.chunks = speech_chunks(j.segs, j.audio)
        pick, reason = route(jobs, engine, lang, langs)
        log(reason)
        words: list[Word] = []
        for j in jobs:
            ws = asr_parakeet(j.wav) if pick == "parakeet" else asr_whisper(j.audio, j.chunks, lang, langs)
            if j.is_me:
                for w in ws:
                    w.speaker = ME
            else:
                assign(ws, j.segs)
            words += ws
    if pick == "parakeet":
        asr_line = f"parakeet-mlx `{MODEL_ID}`"
    else:
        asr_line = f"mlx-whisper `{WHISPER_ID}`, languages: {fmt_shares(lang_shares([c for j in jobs for c in j.chunks]))}"
    spk = sorted({w.speaker for w in words}, key=lambda s: (s != ME, len(s), s))
    st = src.stat()
    started = dt.datetime.fromtimestamp(getattr(st, "st_birthtime", st.st_mtime))
    elapsed = time.monotonic() - t0
    lines = [
        f"# Transcript: {src.stem}",
        "",
        f"- Source: `{src}`",
        f"- Recorded: {started:%Y-%m-%d %H:%M}",
        f"- Duration: {hms(duration)}",
        f"- ASR: {asr_line}; diarization: FluidAudio offline (pyannote Community-1)",
        f"- Mode: {mode}; engine {reason}",
        f"- Speakers ({len(spk)}): {', '.join(spk)}",
        f"- Processed in {elapsed:.0f} s on {dt.datetime.now():%Y-%m-%d %H:%M}",
        "",
        "---",
        "",
    ]
    lines += [f"**[{hms(s)}] {who}:** {text}\n" for s, who, text in turns(words)]
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    dst = out_path(src)
    tmp_dst = dst.with_suffix(".md.tmp")
    tmp_dst.write_text("\n".join(lines))
    os.replace(tmp_dst, dst)
    log(f"{src.name}: {hms(duration)} audio in {elapsed:.0f} s, {len(spk)} speakers -> {dst}")
    return dst


def created(p: Path) -> float:
    st = p.stat()
    return getattr(st, "st_birthtime", st.st_mtime)


def is_busy(p: Path) -> bool:
    """True while another process (OBS) has the file open or it was written in the last 30 s."""
    if time.time() - p.stat().st_mtime < 30:
        return True
    return subprocess.run(["lsof", "-t", "--", str(p)], capture_output=True).returncode == 0


def wait_until_done(p: Path, poll_s: float = 30.0) -> None:
    if is_busy(p):
        log(f"waiting for recording to finish: {p.name}")
    while is_busy(p):
        time.sleep(poll_s)


def notify(title: str, msg: str) -> None:
    esc = lambda s: s.replace("\\", "\\\\").replace('"', '\\"')
    subprocess.run(["osascript", "-e", f'display notification "{esc(msg)}" with title "{esc(title)}"'],
                   capture_output=True)


def recordings() -> list[Path]:
    return sorted((p for p in REC_DIR.iterdir() if p.suffix.lower() in EXTS and p.is_file()),
                  key=lambda p: p.stat().st_mtime)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="*", type=Path, help="recordings (default: newest in ~/Movies/OBS Recordings)")
    ap.add_argument("--all-new", action="store_true", help="every recording without a transcript")
    ap.add_argument("--force", action="store_true", help="regenerate existing transcripts")
    ap.add_argument("--speakers", type=int, help="total speaker count hint (including you)")
    ap.add_argument("--since", type=dt.datetime.fromisoformat,
                    help="with --all-new: only recordings created at/after this ISO time")
    ap.add_argument("--wait-busy", action="store_true",
                    help="wait for files still being recorded (open by OBS) instead of reading them early")
    ap.add_argument("--notify", action="store_true", help="macOS notification per finished transcript")
    ap.add_argument("--engine", choices=("auto", "parakeet", "whisper"), default="auto",
                    help=f"ASR engine (auto: Parakeet if English >= {EN_SHARE:.0%} of sampled speech, else Whisper)")
    ap.add_argument("--lang", help="force one language for every Whisper chunk, e.g. uk (auto: en -> Parakeet)")
    ap.add_argument("--langs", default=",".join(LANGS),
                    help="comma-separated language-ID candidates (default: %(default)s)")
    a = ap.parse_args()
    langs = tuple(x.strip() for x in a.langs.split(",") if x.strip())

    if a.files:
        files = [f.expanduser().resolve() for f in a.files]
    elif a.all_new:
        cutoff = a.since.timestamp() if a.since else 0.0
        files = [p for p in recordings() if not out_path(p).exists() and created(p) >= cutoff]
    else:
        recs = recordings()
        files = recs[-1:] if recs else []
    if not files:
        log("nothing to do")
        return
    failed = 0
    for f in files:
        if not f.exists():
            log(f"missing: {f}")
            failed += 1
            continue
        if out_path(f).exists() and not a.force:
            log(f"skip (exists, use --force): {out_path(f)}")
            continue
        try:
            if a.wait_busy:
                wait_until_done(f)
            elif is_busy(f):
                log(f"skip (still being recorded, use --wait-busy): {f.name}")
                continue
            dst = transcribe(f, a.speakers, a.engine, a.lang, langs)
            print(dst)
            if a.notify:
                notify("Transcript ready", f"{f.stem} -> transcripts/{dst.name}")
        except Exception as e:  # keep going on batch runs
            detail = e.stderr.strip()[-2000:] if isinstance(e, subprocess.CalledProcessError) and e.stderr else ""
            log(f"FAILED {f.name}: {e} {detail}")
            if a.notify:
                notify("Transcription failed", f"{f.name}: {e}"[:200])
            failed += 1
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
