#!/usr/bin/env bash
# Idempotent setup for obs-transcribe (macOS / Apple Silicon only).
# - Builds FluidAudio CLI at the latest release tag -> ~/.local/bin/fluidaudiocli
# - Pre-downloads Parakeet (HF cache) and FluidAudio diarization models.
set -euo pipefail

DIR="$HOME/.local/share/fluidaudio"
BIN="$HOME/.local/bin"
REPO="https://github.com/FluidInference/FluidAudio.git"
HERE="$(cd "$(dirname "$0")" && pwd)"

[ "$(uname -s)-$(uname -m)" = "Darwin-arm64" ] || { echo "obs-transcribe needs macOS on Apple Silicon" >&2; exit 1; }
for c in ffmpeg ffprobe uv swift git; do command -v "$c" >/dev/null || { echo "missing: $c" >&2; exit 1; }; done

TAG="$(git ls-remote --tags --refs --sort=-v:refname "$REPO" 'v*' | head -1 | sed 's#.*refs/tags/##')"
[ -n "$TAG" ] || { echo "could not resolve FluidAudio release tag" >&2; exit 1; }

if [ ! -d "$DIR/.git" ]; then
  git clone --quiet --depth 1 --branch "$TAG" "$REPO" "$DIR"
fi
CUR="$(git -C "$DIR" describe --tags --exact-match 2>/dev/null || echo none)"
if [ "$CUR" != "$TAG" ]; then
  echo "FluidAudio $CUR -> $TAG"
  git -C "$DIR" fetch --quiet --depth 1 origin tag "$TAG"
  git -C "$DIR" checkout --quiet "$TAG"
fi

EXE="$DIR/.build/release/fluidaudiocli"
STAMP="$DIR/.build/release/.built-tag"
if [ ! -x "$EXE" ] || [ "$(cat "$STAMP" 2>/dev/null)" != "$TAG" ]; then
  echo "Building fluidaudiocli $TAG (a few minutes)..."
  (cd "$DIR" && swift build -c release --product fluidaudiocli)
  echo "$TAG" > "$STAMP"
fi
mkdir -p "$BIN"
ln -sf "$EXE" "$BIN/fluidaudiocli"

TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
echo "Warming diarization models..."
ffmpeg -nostdin -v error -f lavfi -i "sine=frequency=220:duration=8" -ar 16000 -ac 1 "$TMP/warm.wav"
"$BIN/fluidaudiocli" process "$TMP/warm.wav" --mode offline --output "$TMP/warm.json" >/dev/null 2>&1 || true

echo "Warming Parakeet + Whisper large-v3 models (~4 GB on first run)..."
uv run --quiet --script "$HERE/transcribe.py" --help >/dev/null
uv run --quiet --with "parakeet-mlx>=0.6" --with "mlx-whisper>=0.4.3" --python ">=3.12,<3.14" python -c "
import mlx.core as mx
from parakeet_mlx import from_pretrained
from mlx_whisper.transcribe import ModelHolder
from_pretrained('mlx-community/parakeet-tdt-0.6b-v3')
ModelHolder.get_model('mlx-community/whisper-large-v3-mlx', mx.float16)"

echo "OK: fluidaudiocli $TAG at $BIN/fluidaudiocli"
