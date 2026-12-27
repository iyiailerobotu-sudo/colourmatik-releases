#!/bin/bash
# colourMatik macOS installer — launched (as root) by "colourMatik Installer.app".
# Installs the colourMatik the app carries (Contents/Resources/payload.zip, packed
# by build-app.sh - nothing is downloaded from GitHub) and sets up EVERYTHING:
# the local engine, the Premiere + After Effects panels, the native effect, and
# login autostart. Runs headless; the app
# shows a live progress bar by reading the PROGRESS file this script writes
# ("PCT|CAP|message" per stage; "100|100|done" on success - or, instead of "done",
# what the person still has to know -, "FAIL|0|reason" on error).
#
# It is run as root (the app asks for the admin password once), then drops to the
# logged-in user for all user-owned steps via `asuser`.
set -u
# Where this script (and payload.zip next to it) lives, then leave that folder:
# it can be a privacy-protected one (Downloads, Desktop) that the processes this
# script starts for the user cannot even read ("getcwd: Operation not permitted").
HERE="$(cd "$(dirname "$0")" && pwd)"
cd / 2>/dev/null || true
# Both in folders only root can change: this runs as root, and in /tmp another
# program could have put a link under these names, to any file of the system.
LOG="/var/log/colourMatik-install.log"
PROGRESS="/var/run/colourMatik/progress"
/bin/mkdir -p /var/run/colourMatik
if [ -t 1 ]; then exec > >(tee -a "$LOG") 2>&1; else exec >> "$LOG" 2>&1; fi
echo "== colourMatik install $(date) =="

# The file belongs to the logged-in user: setup.sh refines the progress as them.
prog() { echo "$1|$2|$3" > "$PROGRESS"; /usr/sbin/chown "${CONSOLE_USER:-root}" "$PROGRESS" 2>/dev/null || true; }

# If this script dies ANYWHERE unexpectedly, surface it on the progress bar —
# the app must never sit on a frozen bar with nothing actually running.
on_exit() {
  code=$?
  [ "$code" -ne 0 ] && [ -n "${DEST:-}" ] && put_back
  /bin/rm -rf "${NEW:-/nonexistent}" "${SRC:-/nonexistent}" "${PYTMP:-/nonexistent}" 2>/dev/null
  if [ "$code" -ne 0 ] && ! /usr/bin/grep -q '^FAIL' "$PROGRESS" 2>/dev/null; then
    prog FAIL 0 "install stopped unexpectedly (code $code) — see $LOG"
  fi
}
trap on_exit EXIT

PANEL_FAILED=""
prog 2 5 "Starting…"

CONSOLE_USER="$(/usr/bin/stat -f%Su /dev/console)"
{ [ -z "$CONSOLE_USER" ] || [ "$CONSOLE_USER" = "root" ]; } && CONSOLE_USER="$(/usr/bin/ls -l /dev/console | awk '{print $3}')"
USER_UID="$(/usr/bin/id -u "$CONSOLE_USER")"
USER_HOME="$(/usr/bin/id -P "$CONSOLE_USER" | awk -F: '{print $(NF-1)}')"      # (dscl breaks a path with a space over two lines)
DEST="$USER_HOME/colourMatik"
echo "user=$CONSOLE_USER uid=$USER_UID home=$USER_HOME"

# run a command as the logged-in user, inside their GUI session
asuser() { /bin/launchctl asuser "$USER_UID" /usr/bin/sudo -H -u "$CONSOLE_USER" "$@"; }
notify() { asuser /usr/bin/osascript -e 'on run a' -e 'display notification (item 1 of a) with title "colourMatik"' -e 'end run' "$1" >/dev/null 2>&1 || true; }
fail()   { echo "FAIL: $1"; prog FAIL 0 "$1"; notify "Install failed — $1"; exit 1; }
# The previous install waits in $PREV until the new engine is set up: an
# install that stops half way (disk full, a broken download) puts it back.
PREV="$USER_HOME/.colourMatik-previous"
put_back() {
  [ -d "$PREV" ] || return 0
  echo "Putting the previous version back."
  /bin/rm -rf "$DEST" && /bin/mv "$PREV" "$DEST"
}

[ -n "$USER_HOME" ] && [ -d "$USER_HOME" ] || fail "could not find the home folder of $CONSOLE_USER"

# 0) unpack the program this installer carries (as the user). It sits next to
#    this script inside the app: Contents/Resources/payload.zip -> colourMatik/
prog 5 10 "Unpacking colourMatik…"
echo "Unpacking colourMatik…"
PAYLOAD="$HERE/payload.zip"
[ -f "$PAYLOAD" ] || fail "this installer is incomplete (no payload.zip) — download it again"
RTZIP="$HERE/runtime.zip"          # the engine's own Python (Apple Silicon)
SRC="$(/usr/bin/mktemp -d "/tmp/colourMatik-src.XXXXXX")"
# Copy it out as root first: a process started for the user via launchctl asuser
# is refused by macOS privacy protection when the installer app sits in
# Downloads / Desktop / Documents without App Translocation (moved there by the
# user, or downloaded without quarantine), so unzipping straight from the app
# would stop at "unzip failed". Root reads it the same way it reads this script.
CANT_READ="could not copy the program out of the installer — free up some disk space, or move colourMatik Installer to Applications and open it again"
/bin/cp "$PAYLOAD" "$SRC/payload.zip" || fail "$CANT_READ"
if [ -f "$RTZIP" ]; then /bin/cp "$RTZIP" "$SRC/runtime.zip" || fail "$CANT_READ"; fi
/usr/sbin/chown -R "$CONSOLE_USER" "$SRC"
asuser /usr/bin/ditto -x -k "$SRC/payload.zip" "$SRC" || fail "unzip failed"
/bin/rm -f "$SRC/payload.zip"
INNER="$SRC/colourMatik"
[ -f "$INNER/version.json" ] || fail "extract failed"
echo "source: $INNER ($(/usr/bin/grep -o '"version": *"[^"]*"' "$INNER/version.json"))"

# 1) place the code in ~/colourMatik (user-owned)
prog 10 13 "Preparing files…"
# The match history lived in the program folder until 1.8.5: keep it where the
# engine keeps it now, before the folder is replaced.
SUPPORT="$USER_HOME/Library/Application Support/colourMatik"
if [ -f "$DEST/matches.log" ] && [ ! -f "$SUPPORT/matches.log" ]; then
  asuser /bin/mkdir -p "$SUPPORT" && asuser /bin/cp -p "$DEST/matches.log" "$SUPPORT/matches.log" || true
fi
NEW="$USER_HOME/.colourMatik-new"                     # complete and checked before it replaces anything
/bin/rm -rf "$NEW"
asuser /usr/bin/ditto "$INNER" "$NEW" && /usr/bin/diff -rq "$INNER" "$NEW" || fail "could not write to $USER_HOME — is the disk full?"

# 2) Python 3.11+ — the ONLY prerequisite. If missing, install the official
#    python.org package: we are root, so `installer` runs silently and
#    deterministically. No Homebrew, no git, no Xcode tools, no system ffmpeg
#    (ffmpeg is bundled via the imageio-ffmpeg pip package).
have_py() {
  for c in python3.11 \
           /Library/Frameworks/Python.framework/Versions/3.11/bin/python3.11 \
           /usr/local/bin/python3.11 /opt/homebrew/bin/python3.11 python3; do
    if "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3,11) else 1)' 2>/dev/null; then
      return 0
    fi
  done
  return 1
}
# With the engine's own Python in the installer nothing at all is downloaded: no
# Python, no pip packages.
USE_RT=""
if [ -f "$RTZIP" ] && [ "$(/usr/bin/uname -m)" = "arm64" ]; then USE_RT=1; fi
if [ -n "$USE_RT" ]; then
  prog 13 30 "Unpacking the engine…"
  echo "Unpacking the engine's own Python…"
  asuser /usr/bin/ditto -x -k "$SRC/runtime.zip" "$NEW" || fail "could not unpack the engine — is the disk full?"
  /bin/rm -f "$SRC/runtime.zip"
  /usr/bin/xattr -dr com.apple.quarantine "$NEW" 2>/dev/null || true
  [ -x "$NEW/runtime/bin/python3" ] || fail "the engine's Python is missing after unpacking"
  # Its packages are built for recent systems. On an older macOS they do not
  # load: then take the packages made for that system from the internet instead.
  if ! asuser "$NEW/runtime/bin/python3" -c 'import fastapi, uvicorn, numpy, scipy, cv2, colour, imageio_ffmpeg, PIL'; then
    echo "The bundled engine does not start on macOS $(/usr/bin/sw_vers -productVersion) — downloading one that does."
    /bin/rm -rf "$NEW/runtime"; USE_RT=""
  fi
fi
if [ -z "$USE_RT" ] && ! have_py; then
  prog 13 30 "Installing Python (official package)…"
  echo "Installing Python 3.11 from python.org…"
  PYTMP="$(/usr/bin/mktemp -d /var/root/colourMatik-python.XXXXXX)"        # only root can put a file here
  PYPKG="$PYTMP/python.pkg"
  /usr/bin/curl -fsSL --connect-timeout 20 --speed-limit 1000 --speed-time 60 --retry 2 \
    "https://www.python.org/ftp/python/3.11.9/python-3.11.9-macos11.pkg" -o "$PYPKG" || fail "the Python download failed — check your internet connection"
  /usr/sbin/pkgutil --check-signature "$PYPKG" | /usr/bin/grep -q "Python Software Foundation (BMM5U3QVKW)" || fail "the Python download is damaged — try again"
  /usr/sbin/installer -pkg "$PYPKG" -target / || fail "Python install failed"
fi
[ -n "$USE_RT" ] || have_py || fail "Python 3.11 not available after install"
/usr/sbin/chown -R "$CONSOLE_USER" "$NEW"
/usr/bin/xattr -dr com.apple.quarantine "$NEW" 2>/dev/null || true
/bin/rm -rf "$PREV"
if [ -e "$DEST" ]; then /bin/mv "$DEST" "$PREV" || fail "could not replace the previous version"; fi
/bin/mv "$NEW" "$DEST" || fail "could not put the new version in place"

# 3) Full engine setup + AI (as the user). setup.sh finds Python itself and
#    refines progress (32 -> 84) via COLOURMATIK_PROGRESS.
PYPATHS="/Library/Frameworks/Python.framework/Versions/3.11/bin:/usr/local/bin:/opt/homebrew/bin"
prog 32 42 "Setting up the engine…"
echo "Running engine setup (venv, deps, AI models)…"
asuser /bin/bash -c 'cd "$1" && COLOURMATIK_PROGRESS="$2" PATH="$3:$PATH" ./setup.sh' sh "$DEST" "$PROGRESS" "$PYPATHS" || fail "engine setup failed"
# Whatever else somebody keeps in the program's folder is theirs and comes along.
# (Not here: the old engine's parts, and what setup.sh retires.)
if [ -d "$PREV" ]; then
  /usr/bin/find "$PREV" -mindepth 1 -maxdepth 1 -print0 | while IFS= read -r -d '' f; do
    n="${f##*/}"
    case "$n" in
      .venv*|runtime|runtime.*|vendor|__pycache__|.DS_Store|matches.log|colourmatik-ae|install.command|notarize.sh|NOTARIZE.md|PLAN-ai-color-match.md|requirements-ai.txt) continue ;;
    esac
    [ -e "$DEST/$n" ] || /bin/mv "$f" "$DEST/$n"
  done
fi
/bin/rm -rf "$PREV"
prog 86 90 "Installing the Premiere panel…"
echo "Installing the Premiere panel…"
asuser /bin/bash -c 'cd "$1" && PATH="$2:$PATH" ./install-panel.sh' sh "$DEST" "$PYPATHS" || { PANEL_FAILED=1; echo "WARN: panel install returned non-zero"; }

# 4) native effect -> Premiere (shared MediaCore) AND After Effects (its own
#    Plug-Ins folder — AE does NOT load effects from MediaCore). We are root here.
prog 90 94 "Installing the colourMatik effect…"
FX="$DEST/colourmatik-fx/colourMatik.plugin"
if [ -d "$FX" ]; then
  MC="/Library/Application Support/Adobe/Common/Plug-ins/7.0/MediaCore"
  /bin/mkdir -p "$MC"
  /bin/rm -rf "$MC/colourMatik.plugin"
  /usr/bin/ditto "$FX" "$MC/colourMatik.plugin"
  /usr/bin/xattr -dr com.apple.quarantine "$MC/colourMatik.plugin" 2>/dev/null || true
  # Hand colourMatik's OWN bundle (only it, not the shared folder) to the user:
  # the panel's one-click updater runs as the user and can then refresh the
  # effect with no password prompt. Premiere loads it as that same user anyway.
  /usr/sbin/chown -R "$CONSOLE_USER" "$MC/colourMatik.plugin"
  echo "Effect installed for Premiere (MediaCore)."
  # every installed After Effects version -> its own Plug-Ins/colourMatik/
  # AE gets the distinct-match-name variant so AE doesn't see MediaCore + its own
  # copy as a "duplicated effect plugin" (display name stays "colourMatik").
  FXAE="$DEST/colourmatik-fx/colourMatik-ae.plugin"; [ -d "$FXAE" ] || FXAE="$FX"
  for AEAPP in /Applications/Adobe\ After\ Effects\ *; do
    AEPLUG="$AEAPP/Plug-Ins"
    [ -d "$AEPLUG" ] || continue
    /bin/mkdir -p "$AEPLUG/colourMatik"
    /bin/rm -rf "$AEPLUG/colourMatik/colourMatik.plugin"
    /usr/bin/ditto "$FXAE" "$AEPLUG/colourMatik/colourMatik.plugin"
    /usr/bin/xattr -dr com.apple.quarantine "$AEPLUG/colourMatik" 2>/dev/null || true
    /usr/sbin/chown -R "$CONSOLE_USER" "$AEPLUG/colourMatik"      # see MediaCore above
    echo "Effect installed for After Effects -> $AEPLUG/colourMatik"
    # remove the deprecated ScriptUI panel from older installs
    /bin/rm -f "$AEAPP/Scripts/ScriptUI Panels/colourMatik.jsx" 2>/dev/null || true
  done
  # AE Match & Apply panel (CEP — full HTML, identical to the Premiere panel).
  # Per-user (no admin needed): Window ▸ Extensions ▸ colourMatik.
  if [ -d "$DEST/colourmatik-cep" ]; then
    CEPDEST="$USER_HOME/Library/Application Support/Adobe/CEP/extensions/com.catheadai.colourmatik"
    /bin/rm -rf "$CEPDEST"
    asuser /bin/mkdir -p "$CEPDEST"
    /usr/bin/ditto "$DEST/colourmatik-cep" "$CEPDEST"
    /usr/sbin/chown -R "$CONSOLE_USER" "$CEPDEST"
    /usr/bin/xattr -dr com.apple.quarantine "$CEPDEST" 2>/dev/null || true
    /usr/bin/find "$CEPDEST" -name ".DS_Store" -delete 2>/dev/null || true
    # allow the (unsigned) extension to load — write as the USER, then flush prefs
    asuser /bin/bash -c 'for v in 9 10 11 12; do defaults write com.adobe.CSXS.$v PlayerDebugMode 1; done' 2>/dev/null || true
    /usr/bin/killall cfprefsd 2>/dev/null || true
    asuser /bin/bash "$DEST/mac/allow-ae-scripts.sh" || true
    echo "AE panel (CEP) installed -> Window / Extensions / colourMatik"
  fi
fi

# 5) start the engine at login (LaunchAgent) + now
prog 94 99 "Starting the engine…"
NOTE="done"
if [ -d "$DEST/.venv" ]; then
  xml() { printf '%s' "$1" | /usr/bin/sed 's/&/\&amp;/g; s/</\&lt;/g; s/>/\&gt;/g'; }
  XDEST="$(xml "$DEST")"; XHOME="$(xml "$USER_HOME")"
  PLIST="$USER_HOME/Library/LaunchAgents/com.colourmatik.engine.plist"
  asuser /bin/mkdir -p "$USER_HOME/Library/LaunchAgents" "$USER_HOME/Library/Logs"
  /bin/cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.colourmatik.engine</string>
  <key>ProgramArguments</key><array>
    <string>$XDEST/.venv/bin/python</string><string>-u</string><string>-m</string><string>colourmatik.webapp</string>
  </array>
  <key>WorkingDirectory</key><string>$XDEST</string>
  <key>EnvironmentVariables</key><dict><key>PATH</key><string>$PYPATHS:/usr/bin:/bin:/usr/sbin:/sbin</string></dict>
  <key>LimitLoadToSessionType</key><string>Aqua</string>
  <key>RunAtLoad</key><true/><key>KeepAlive</key><true/>
  <key>ProcessType</key><string>Interactive</string><key>ThrottleInterval</key><integer>5</integer>
  <key>StandardOutPath</key><string>$XHOME/Library/Logs/colourmatik-engine.log</string>
  <key>StandardErrorPath</key><string>$XHOME/Library/Logs/colourmatik-engine.log</string>
</dict></plist>
PL
  /usr/sbin/chown "$CONSOLE_USER" "$PLIST"
  # Swap the engine's LaunchAgent. `bootout` returns before launchd has
  # finished removing the running job, and a `bootstrap` in that window fails
  # with "5: Input/output error"; the `load -w` fallback then landed while the
  # old job was still being removed and was dropped with it - both silently.
  # On 25 Nov 2026 the service was registered and removed in the same
  # millisecond, so the engine ran only as the fallback child of this
  # installer, and macOS stopped it together with the installer's admin helper
  # 3 h 43 min later: "it worked once, then it stopped". So: wait until the old
  # job is gone, bootstrap with retries, and ask launchd whether it holds the
  # job. launchctl's own errors go to the install log.
  LABEL="com.colourmatik.engine"
  asuser /bin/launchctl bootout "gui/$USER_UID/$LABEL" 2>/dev/null || true
  for i in $(seq 1 40); do
    asuser /bin/launchctl print "gui/$USER_UID/$LABEL" >/dev/null 2>&1 || break
    sleep 0.5
  done
  AGENT_OK=""
  for i in 1 2 3 4 5 6; do
    asuser /bin/launchctl bootstrap "gui/$USER_UID" "$PLIST" 2>&1 | sed 's/^/  launchctl: /'
    if asuser /bin/launchctl print "gui/$USER_UID/$LABEL" >/dev/null 2>&1; then AGENT_OK=1; break; fi
    sleep 2
  done
  if [ -n "$AGENT_OK" ]; then
    echo "Engine LaunchAgent registered with launchd."
  else
    echo "WARNING: launchd did not take the engine's LaunchAgent - it loads at the next login."
  fi
  # "configured" is not "running": even a healthy engine needs ~30s of imports
  # before it serves. Verify by ASKING it, and never claim success blind - a
  # reinstall that killed the service and could not restart it is exactly the
  # "everything is broken and slow" report from the field. It must be THIS engine:
  # another program, or another user's engine, can hold the port.
  WANT="$(/usr/bin/sed -n 's/.*"version": *"\([^"]*\)".*/\1/p' "$DEST/version.json" | /usr/bin/head -1)"
  ours() {
    case "$1" in *'"name":"colourMatik"'*"\"version\":\"$WANT\""*) ;; *) return 1 ;; esac
    case "$1" in *"\"home\":\"$USER_HOME\""*) ;; *) return 1 ;; esac
  }
  ENGINE_OK=""
  for i in $(seq 1 45); do
    if ours "$(/usr/bin/curl -s --max-time 2 "http://127.0.0.1:8765/version" 2>/dev/null)"; then
      ENGINE_OK=1; break
    fi
    # held by somebody else: waiting longer changes nothing
    if [ "$i" -ge 8 ]; then
      HOLDER="$(/usr/sbin/lsof -nP -iTCP:8765 -sTCP:LISTEN -FucL 2>/dev/null)"
      HUSER="$(printf '%s\n' "$HOLDER" | /usr/bin/sed -n 's/^L//p' | /usr/bin/head -1)"
      HCMD="$(printf '%s\n' "$HOLDER" | /usr/bin/sed -n 's/^c//p' | /usr/bin/head -1)"
      if [ -n "$HUSER" ] && [ "$HUSER" != "$CONSOLE_USER" ]; then
        NOTE="colourMatik's engine cannot run yet: $HUSER is also logged in on this Mac and their $HCMD uses its connection. Log $HUSER out, then click Start engine in the panel."; break
      elif [ -n "$HCMD" ] && ! printf '%s' "$HCMD" | /usr/bin/grep -qi python; then
        NOTE="colourMatik's engine cannot run yet: the program $HCMD uses its connection (port 8765). Quit it, then click Start engine in the panel."; break
      fi
    fi
    [ "$i" = "15" ] && asuser /bin/launchctl kickstart "gui/$USER_UID/$LABEL" 2>/dev/null || true
    # Last resort, only when launchd does not hold the job: start the engine
    # in a session of its own. A plain `nohup ... &` stays in this installer's
    # process group, and macOS ends that group with the admin helper.
    # ($DEST / $USER_HOME: this script never defines $DIR or $HOME_DIR, and under
    # `set -u` referencing them aborted the whole install at this line)
    if [ "$i" = "25" ] && [ -z "$AGENT_OK" ]; then
      asuser /bin/sh -c 'cd "$1" && exec ./.venv/bin/python -c "$2" "$3"' sh "$DEST" \
        'import subprocess, sys
log = open(sys.argv[1], "ab")
subprocess.Popen([sys.executable, "-u", "-m", "colourmatik.webapp"], stdin=subprocess.DEVNULL,
                 stdout=log, stderr=log, start_new_session=True)' \
        "$USER_HOME/Library/Logs/colourmatik-engine.log" 2>/dev/null || true
    fi
    sleep 2
  done
  if [ -n "$ENGINE_OK" ]; then
    echo "Engine is up and answering."
  else
    [ "$NOTE" != "done" ] || NOTE="The engine has not answered yet. Give it a minute; if the panel still can't reach it, restart this Mac."
    echo "WARNING: $NOTE"
  fi
fi

# Never "done" without the panel: it is the only part people see.
[ -z "$PANEL_FAILED" ] || fail "everything is installed except the Premiere panel — see $LOG"

echo "== colourMatik install done $(date) =="
prog 100 100 "$NOTE"
if [ "$NOTE" = "done" ]; then notify "colourMatik is ready! Restart Premiere Pro."; else notify "$NOTE"; fi
exit 0
