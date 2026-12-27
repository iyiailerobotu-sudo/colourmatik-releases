#!/usr/bin/env bash
# colourMatik — one-shot setup. Creates the Python venv and installs the
# engine. Re-run any time; it is idempotent.
# Needs ONLY Python 3.11+ — no Homebrew, no git, no system ffmpeg (ffmpeg is
# bundled via the imageio-ffmpeg pip package).
set -e
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"
# Another Python's settings, and packages the user installed for themselves, have
# no place in the engine's (colourmatik/__init__.py does the same when it runs).
unset PYTHONHOME PYTHONPATH PYTHONSTARTUP
export PYTHONNOUSERSITE=1

# Optional progress reporting: when COLOURMATIK_PROGRESS is set to a file path,
# write "PCT|CAP|message" stage markers there (read by the installer progress bar).
# A failed write must NEVER kill the setup (set -e) — progress is cosmetic.
prog() { { [ -n "${COLOURMATIK_PROGRESS:-}" ] && echo "$1|$2|$3" > "$COLOURMATIK_PROGRESS"; } 2>/dev/null || true; }

# What earlier versions shipped and this one no longer has: an update copies over
# the old program and never took these away (the AI pack alone is 290 MB).
if [ ! -e .git ]; then
  rm -rf vendor/CanonCGT colourmatik-ae install.command notarize.sh NOTARIZE.md PLAN-ai-color-match.md \
         requirements-ai.txt colourmatik/canoncgt.py colourmatik/modflows.py colourmatik/neural.py \
         colourmatik-uxp/README.md windows/install-windows.cmd windows/colourMatik-Setup-Windows.cmd
  rmdir vendor 2>/dev/null || true
fi

# A freshly installed engine is slow the first time it runs: macOS checks every
# new library when it is first loaded (the first match after an install took
# 37 s, every later one 4). Run one tiny match here, under the installer's
# progress bar, instead of in the user's first match.
WARMUP='import colourmatik.webapp
import numpy as np, subprocess, imageio_ffmpeg, cv2
from colourmatik.match import match_shots
r = np.random.default_rng(0)
match_shots(r.random((96, 128, 3)), r.random((96, 128, 3)), size=17)
subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-version"], capture_output=True)'
warm_up() {
  prog 42 44 "Preparing the engine (first run)…"
  echo "==> Preparing the engine (first run)"
  ./.venv/bin/python -c "$WARMUP" >/dev/null 2>&1 || true
}

# The engine's own Python, when the installer carried one (runtime/, Apple
# Silicon): the packages are already in it, so nothing is downloaded and pip
# never runs. .venv is a thin layer over it (--system-site-packages), rebuilt
# whenever the runtime changes; everything else keeps calling .venv/bin/python.
RT="$DIR/runtime"
ENGINE_IMPORTS='import fastapi, uvicorn, numpy, scipy, cv2, colour, imageio_ffmpeg, PIL'
if [ -x "$RT/bin/python3" ] && "$RT/bin/python3" -c "$ENGINE_IMPORTS" 2>/dev/null; then
  WANT="$(cat "$RT/RUNTIME_ID" 2>/dev/null || echo runtime)"
  HAVE="$(cat .venv/RUNTIME_ID 2>/dev/null || echo none)"
  if [ "$WANT" != "$HAVE" ] || ! ./.venv/bin/python -c "$ENGINE_IMPORTS" 2>/dev/null; then
    prog 32 40 "Creating the engine environment…"
    echo "==> Creating .venv on the bundled runtime ($WANT)"
    # Built beside the old one and swapped in only when it starts: a failed
    # build must never leave no environment. A running engine keeps the files
    # it has open; the restarted one starts on the new venv.
    rm -rf .venv.new
    "$RT/bin/python3" -m venv --system-site-packages .venv.new
    ./.venv.new/bin/python -c "$ENGINE_IMPORTS" 2>/dev/null \
      || { rm -rf .venv.new; echo "ERROR: the engine environment on the bundled runtime does not start."; exit 1; }
    echo "$WANT" > .venv.new/RUNTIME_ID
    rm -rf .venv && mv .venv.new .venv
  fi
  ./.venv/bin/python -c "$ENGINE_IMPORTS" 2>/dev/null \
    || { echo "ERROR: the engine environment on the bundled runtime does not start."; exit 1; }
  echo "==> Engine environment ready (bundled runtime, nothing downloaded)."
  warm_up
  exit 0
fi

# Find Python 3.11+: $PYTHON override, PATH, python.org framework, Homebrew.
find_py() {
  for c in "${PYTHON:-}" python3.11 python3.12 python3.13 \
           /Library/Frameworks/Python.framework/Versions/3.11/bin/python3.11 \
           /usr/local/bin/python3.11 /opt/homebrew/bin/python3.11 python3; do
    [ -n "$c" ] || continue
    if "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3,11) else 1)' 2>/dev/null; then
      echo "$c"; return 0
    fi
  done
  return 1
}
PY="$(find_py)" || { echo "ERROR: Python 3.11+ not found."; exit 1; }

prog 32 37 "Creating the engine environment…"
echo "==> Creating virtualenv (.venv) with $PY"
# a venv left on a removed runtime cannot start: start it over
if [ -f .venv/RUNTIME_ID ] && [ ! -x "$RT/bin/python3" ]; then rm -rf .venv; fi
[ -d .venv ] || "$PY" -m venv .venv
./.venv/bin/python -m pip install --quiet --upgrade pip

prog 37 42 "Installing the engine…"
echo "==> Installing base engine deps"
# --prefer-binary: the newest OpenCV has no ready package for macOS 12-14, and
# building it from source needs Apple's developer tools and most of an hour.
./.venv/bin/python -m pip install --quiet --prefer-binary -r requirements.txt

warm_up
echo "==> Done. Start the engine with:  ./colourmatik-app"
