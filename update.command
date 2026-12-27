#!/bin/bash
# colourMatik — update to the latest version. Double-click this.
# Downloads the newest macOS installer (one file, from releases.catheadai.com),
# takes the program out of it, refreshes deps, and reinstalls the panel + effect.
#
# The whole script is one { ... } block: bash reads a script as it runs, and the
# update below overwrites this very file - a block is read in full before any of
# it executes.
{
set -uo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"; cd "$DIR"
B='\033[1;34m'; G='\033[1;32m'; N='\033[0m'
# The panel shows a live progress bar by polling this file through the engine
# (GET /update_progress). Format: "pct|message", or "FAIL|reason".
PROG="$HOME/Library/Application Support/colourMatik/update_progress"
mkdir -p "$(dirname "$PROG")" 2>/dev/null || true
TMP="$(mktemp -d /tmp/colourMatik-upd.XXXXXX)"
prog() { printf '%s|%s' "$1" "$2" > "$PROG" 2>/dev/null || true; }
fail() { printf 'FAIL|%s' "$1" > "$PROG" 2>/dev/null || true; exit 1; }
# Unexpected exits still end the panel's bar - without replacing the specific
# reason fail() already wrote.
trap 'st=$?; rm -rf "$TMP"; if [ $st -ne 0 ] && ! grep -q "^FAIL" "$PROG" 2>/dev/null; then printf "FAIL|update stopped (code %s) - see update.log" "$st" > "$PROG" 2>/dev/null; fi' EXIT
prog 5 "Downloading the newest colourMatik"
echo "${B}==> Updating colourMatik...${N}"

# One file, from our own download server (releases.catheadai.com - Cloudflare
# R2, not GitHub): its latest.json names colourMatik-mac.zip with its size and
# SHA-256, and the download must match both. The User-Agent says what we are,
# never a browser. The installer app in the zip carries the program as
# payload.zip: no git pull, no source zip, no raw files.
LATEST="https://releases.catheadai.com/colourmatik/latest.json"
DOWNLOADS="https://releases.catheadai.com/colourmatik/"
PY=""
for c in "$DIR/.venv/bin/python" /Library/Frameworks/Python.framework/Versions/3.11/bin/python3.11 \
         /usr/local/bin/python3 /opt/homebrew/bin/python3; do
  [ -x "$c" ] && { PY="$c"; break; }
done
[ -n "$PY" ] || fail "Python is missing - run the colourMatik installer again"
NOW="$("$PY" -c 'import json,sys; print(json.load(open(sys.argv[1]))["version"])' "$DIR/version.json" 2>/dev/null || echo unknown)"
UA="colourMatik-updater/$NOW (macOS)"
# a connection that hangs must end: the panel's bar stood still for ever
CURL=(curl -fsSL --connect-timeout 20 --speed-limit 1000 --speed-time 60 --retry 2 -A "$UA")
"${CURL[@]}" "$LATEST" -o "$TMP/latest.json" \
  || fail "could not reach the download server - check your internet connection"
ASSET="$("$PY" -c 'import json,sys
m = json.load(open(sys.argv[1])).get("mac") or {}
ok = str(m.get("url", "")).startswith(sys.argv[2]) and m.get("size") and m.get("sha256") and m.get("version")
print("%s %d %s %s" % (m["url"], m["size"], str(m["sha256"]).lower(), m["version"]) if ok else "")' "$TMP/latest.json" "$DOWNLOADS")"
[ -n "$ASSET" ] || fail "the download server names no Mac installer"
read -r ASSET_URL ASSET_SIZE ASSET_SHA ASSET_VER <<< "$ASSET"
echo "==> Downloading colourMatik $ASSET_VER ($ASSET_SIZE bytes)..."
# "?v=": the server's cache can hold the previous file under the fixed name for
# a while; an address per version is always fetched fresh.
"${CURL[@]}" "$ASSET_URL?v=$ASSET_VER" -o "$TMP/colourMatik-mac.zip" \
  || fail "download failed - check your internet connection"
[ "$(wc -c < "$TMP/colourMatik-mac.zip" | tr -d ' ')" = "$ASSET_SIZE" ] || fail "the download is incomplete - try again"
[ "$(shasum -a 256 "$TMP/colourMatik-mac.zip" | awk '{print $1}')" = "$ASSET_SHA" ] || fail "the download does not match the server's checksum - try again"
ditto -x -k "$TMP/colourMatik-mac.zip" "$TMP/app" || fail "could not unpack the download"
# Only what we signed ourselves runs, whatever the server hands out.
APP="$(find "$TMP/app" -maxdepth 1 -name '*.app' | head -1)"
codesign --verify --strict -R='anchor apple generic and certificate leaf[subject.OU] = "PCH6L56487"' "$APP" \
  || fail "the download is not signed by colourMatik - try again"
PAYLOAD="$(find "$TMP/app" -path '*.app/Contents/Resources/payload.zip' | head -1)"
[ -n "$PAYLOAD" ] || fail "that installer carries no program (an old build) - download colourMatik again from catheadai.com"
ditto -x -k "$PAYLOAD" "$TMP/src" || fail "could not unpack the program"
[ -f "$TMP/src/colourMatik/version.json" ] || fail "unexpected program layout"
# Over the installed copy, in place: .venv and slot files are not part
# of the program and are left alone; setup.sh below refreshes deps.
FULL="could not write the new version into $DIR - is the disk full?"
ditto "$TMP/src/colourMatik" "$DIR" || fail "$FULL"
(cd "$TMP/src/colourMatik" && find . -type f -print0) | while IFS= read -r -d '' f; do cmp -s "$TMP/src/colourMatik/$f" "$DIR/$f" || exit 1; done || fail "$FULL"
# The engine's own Python travels next to the program (Apple Silicon). It is
# replaced only when it changed: unpacked beside the old one, then swapped in.
# The running engine keeps the files it has open; the restart below uses the
# new one (setup.sh rebuilds .venv on it).
RTZIP="$(find "$TMP/app" -path '*.app/Contents/Resources/runtime.zip' | head -1)"
if [ -n "$RTZIP" ] && [ "$(uname -m)" = "arm64" ]; then
  NEW_RT="$(unzip -p "$RTZIP" runtime/RUNTIME_ID 2>/dev/null || true)"
  OLD_RT="$(cat "$DIR/runtime/RUNTIME_ID" 2>/dev/null || true)"
  if [ -n "$NEW_RT" ] && [ "$NEW_RT" != "$OLD_RT" ]; then
    prog 15 "Updating the engine's Python"
    echo "==> Engine runtime: ${OLD_RT:-none} -> $NEW_RT"
    rm -rf "$DIR/runtime.new" "$DIR/runtime.old"
    ditto -x -k "$RTZIP" "$DIR/runtime.new" || fail "could not unpack the engine's Python - is the disk full?"
    # It replaces the old one only if it starts on this Mac (its packages are made
    # for recent systems; without it setup.sh takes the ones made for this one).
    if "$DIR/runtime.new/runtime/bin/python3" -c 'import fastapi, uvicorn, numpy, scipy, cv2, colour, imageio_ffmpeg, PIL' 2>/dev/null; then
      if [ -d "$DIR/runtime" ]; then mv "$DIR/runtime" "$DIR/runtime.old"; fi
      mv "$DIR/runtime.new/runtime" "$DIR/runtime" \
        || { [ -d "$DIR/runtime.old" ] && mv "$DIR/runtime.old" "$DIR/runtime"; fail "could not put the engine's Python in place"; }
    else
      echo "==> The new engine runtime does not start on macOS $(sw_vers -productVersion): keeping what is here."
    fi
    rm -rf "$DIR/runtime.new" "$DIR/runtime.old"
  fi
fi
rm -rf "$TMP"

prog 25 "Refreshing the engine"
echo "${B}==> Refreshing engine + AI...${N}"
./setup.sh || fail "engine setup failed - see update.log"
prog 75 "Reinstalling the panels"
echo "${B}==> Reinstalling panel + effect...${N}"
./install-panel.sh || echo "WARNING: the Premiere panel was not updated (see above)"
# The AE (CEP) panel is per-user — refresh it DIRECTLY. install-effect.sh also
# copies it, but that script needs sudo for the effect first and a silent
# background run has no way to ask for a password, so it can bail before the
# CEP step; this guarantees the panel never stays stale.
CEPDEST="$HOME/Library/Application Support/Adobe/CEP/extensions/com.catheadai.colourmatik"
if [ -d colourmatik-cep ]; then
  mkdir -p "$CEPDEST" && cp -R colourmatik-cep/. "$CEPDEST"/ 2>/dev/null || true
fi
prog 85 "Reinstalling the effect"
./install-effect.sh || true
prog 96 "Restarting the engine"
# Restart the engine on the new code. When launchd does not hold the engine
# (an installer before 1.8.5 could leave it running only as its own child, which
# macOS later stopped with the installer), register the LaunchAgent and stop the
# stray copy, so the new engine is launchd's and comes back by itself.
LABEL=com.colourmatik.engine
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
if launchctl print "gui/$(id -u)/$LABEL" >/dev/null 2>&1; then
  launchctl kickstart -k "gui/$(id -u)/$LABEL" 2>/dev/null || true
elif [ -f "$PLIST" ]; then
  pkill -f "colourmatik.webapp" 2>/dev/null || true
  for i in 1 2 3 4 5 6; do
    launchctl bootstrap "gui/$(id -u)" "$PLIST" 2>/dev/null
    launchctl print "gui/$(id -u)/$LABEL" >/dev/null 2>&1 && break
    sleep 2
  done
fi
prog 100 "Done"

echo "${G}==> Updated. Restart Premiere Pro.${N}"
[ -t 0 ] && { printf "(press any key)"; read -rn1 _; echo; } || true
exit 0
}
