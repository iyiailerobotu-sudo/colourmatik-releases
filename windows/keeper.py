# colourMatik - runs the engine with no console window, and keeps it running.
#   .venv\Scripts\pythonw.exe -I windows\keeper.py
# Started by the Startup shortcut at login, by Setup, by the updater and by "Start
# engine". Engine output goes to %LOCALAPPDATA%\colourMatik\engine.log.
#
# If the engine stops (a crash, a killed process) it is started again within
# seconds - what launchd's KeepAlive does on the Mac.
#
# One keeper per user: keeper.lock (in %APPDATA%\colourMatik) stays open while it
# runs and no other keeper can open it. A new keeper waits up to 30 s for it - the
# keeper it replaces may still be leaving - then gives up.
# Whoever stops the engine on purpose (the updater, the uninstaller, Setup, diag)
# first writes keeper.stop: every keeper that is already there then leaves instead
# of starting the engine again, and the next one removes the file.
#
# Until 2.0.1 this was a VBScript (engine-hidden.vbs), which Windows 11 turns off
# in 2027. Only the standard library here: it must start whatever state the
# engine's own packages are in.
import ctypes
import http.client
import json
import os
import signal
import subprocess
import sys
import time
import traceback
import uuid

SELF = os.path.abspath(__file__)
ROOT = os.path.dirname(os.path.dirname(SELF))
PY = os.path.join(ROOT, ".venv", "Scripts", "python.exe")
DATA = os.path.join(os.environ.get("APPDATA", ""), "colourMatik")
LOGS = os.path.join(os.environ.get("LOCALAPPDATA", ""), "colourMatik")
LOCK, STOP = os.path.join(DATA, "keeper.lock"), os.path.join(DATA, "keeper.stop")
LOG = os.path.join(LOGS, "engine.log")
PORT = 8765
TICK = 1.0                                              # one second (tests hurry)
STUCK = 180                                             # seconds: an engine this old that does not answer is stuck
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
LINK = "colourMatik Engine.lnk"


def log(text):
    try:
        with open(LOG, "a", encoding="utf-8", errors="replace") as f:
            f.write(f"[keeper {time.strftime('%Y-%m-%d %H:%M:%S')}] {text.rstrip()}\n")
    except OSError:
        pass


class Stop:
    """keeper.stop. One that was already there when this keeper started was meant
    for the keeper before it (the updater writes it, then starts a new keeper);
    any later one is for this keeper, also while it still waits for the lock."""
    def __init__(self):
        self.old = self._stamp()

    def _stamp(self):
        try:
            return os.stat(STOP).st_mtime_ns
        except OSError:
            return None

    def asked(self):
        now = self._stamp()
        return now is not None and now != self.old

    def clear(self):
        try:
            os.remove(STOP)
        except OSError:
            pass
        self.old = self._stamp()

    def wait(self, seconds):
        """Rest, but leave within a second when asked to."""
        for _ in range(seconds):
            if self.asked():
                return
            time.sleep(TICK)


def take_lock():
    """keeper.lock, open so that others may read it and nobody else write it (the
    VBScript keeper of 2.0.1 and older opens it the same way). None: it is taken."""
    import msvcrt
    k = ctypes.WinDLL("kernel32")
    k.CreateFileW.restype = ctypes.c_void_p
    k.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
                              ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
    GENERIC_WRITE, SHARE_READ, OPEN_ALWAYS, NORMAL = 0x40000000, 1, 4, 0x80
    h = k.CreateFileW(LOCK, GENERIC_WRITE, SHARE_READ, None, OPEN_ALWAYS, NORMAL, None)
    if h is None or h == ctypes.c_void_p(-1).value:
        return None
    return msvcrt.open_osfhandle(h, os.O_WRONLY)


def note_engine(lock, text):
    """The running engine's process and start time, for unhang()."""
    try:
        os.lseek(lock, 0, os.SEEK_SET)
        os.ftruncate(lock, 0)
        os.write(lock, text.encode("ascii"))
    except OSError:
        pass


def is_engine(pid):
    """Is this process our engine? Windows gives a number that was in use to the
    next program that starts, and a note can be older than that."""
    k = ctypes.WinDLL("kernel32")
    k.OpenProcess.restype = ctypes.c_void_p
    k.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    k.QueryFullProcessImageNameW.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_uint32)]
    k.CloseHandle.argtypes = [ctypes.c_void_p]
    h = k.OpenProcess(0x1000, False, pid)               # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    try:
        name, size = ctypes.create_unicode_buffer(1024), ctypes.c_uint32(1024)
        return bool(k.QueryFullProcessImageNameW(h, 0, name, ctypes.byref(size))) and os.path.normcase(name.value) == os.path.normcase(PY)
    finally:
        k.CloseHandle(h)


def unhang():
    """Someone clicked "Start engine" and for half a minute no engine answered,
    while another keeper is there. True: that one rests between two tries (or
    keeps nothing), so this one should take its place. An engine that started long
    ago is stuck: it is ended here, and its keeper starts a new one. (A slow first
    start is left alone.)"""
    try:
        with open(LOCK, encoding="ascii") as f:
            note = f.read().split()
        if len(note) != 2:
            return True
        pid, since = int(note[0]), float(note[1])
        if time.time() - since > STUCK:
            if not is_engine(pid):
                return True
            log(f"the engine ({pid}) does not answer: ending it")
            os.kill(pid, signal.SIGTERM)
    except (OSError, ValueError):
        pass
    return False


def engine_answers():
    """Is a colourMatik engine serving? (http.client: no proxy settings)"""
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=2 * TICK)
    try:
        c.request("GET", "/version")
        r = c.getresponse()
        return r.status == 200 and json.loads(r.read(4096)).get("name") == "colourMatik"
    except (OSError, ValueError, AttributeError, http.client.HTTPException):
        return False
    finally:
        c.close()


def engine_env():
    """The engine's environment: other programs' Python settings (PYTHONHOME alone
    stops it from starting) and the updater's variables stay out; COLOURMATIK_KEEPER
    tells it that it is kept, so its "Restart engine" can simply exit."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("PYTHON", "CMK", "COLOURMATIK_"))}
    env.update(COLOURMATIK_KEEPER="1", PYTHONNOUSERSITE="1", PYTHONIOENCODING="utf-8:backslashreplace")
    return env


def run_engine(lock, stop):
    """One life of the engine. True: it did its work - it lasted, or it left by
    itself with 0 ("Restart engine"). Whoever writes keeper.stop ends the engine too,
    but may not see it (Windows' process list can be out of order): so it ends here."""
    t0, code = time.monotonic(), 1
    try:
        try:
            if os.path.getsize(LOG) > 5_000_000:
                os.replace(LOG, LOG + ".old")
        except OSError:
            pass
        try:
            out = open(LOG, "ab")
        except OSError:                                 # an engine without a log beats no engine
            out = open(os.devnull, "wb")
        with out:
            p = subprocess.Popen([PY, "-u", "-m", "colourmatik.webapp"], cwd=ROOT, env=engine_env(),
                                 stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, creationflags=NO_WINDOW)
        note_engine(lock, f"{p.pid} {time.time():.0f}")
        while code is not None and p.poll() is None:
            if stop.asked():
                p.terminate()
                p.wait(10)
                break
            time.sleep(TICK / 2)
        code = p.poll()
        note_engine(lock, "")
    except (OSError, subprocess.TimeoutExpired) as e:
        log(f"could not start or end the engine: {e}")
    return code == 0 or time.monotonic() - t0 > 120


def keep():
    for d in (DATA, LOGS):
        os.makedirs(d, exist_ok=True)
    stop, lock, answered = Stop(), take_lock(), False
    for _ in range(30):
        if lock is not None or stop.asked():
            break
        answered = answered or engine_answers()
        time.sleep(TICK)
        lock = take_lock()
    if lock is None and not answered and not stop.asked() and unhang():
        log("taking over from a keeper that rests")
        try:
            with open(STOP, "w"):
                pass
        except OSError:
            return
        stop = Stop()                                   # (this one is for the other keeper)
        for _ in range(15):
            lock = take_lock()
            if lock is not None or stop.asked():
                break
            time.sleep(TICK)
    if lock is None or stop.asked():
        return
    note_engine(lock, "")                               # what is in it is from before
    stop.clear()
    fix_links()
    pause = 3
    while not stop.asked() and os.path.exists(PY):      # (gone: uninstalled or moved)
        if engine_answers():
            # Another engine is serving (one started by hand in a console, or by an
            # updater older than 1.8.5): watch it, and take over when it is gone.
            stop.wait(5)
            continue
        fine = run_engine(lock, stop)
        # An engine that stops at once (port taken, broken environment) is retried
        # less and less often, up to every 5 minutes.
        pause = 3 if fine else min(pause * 2, 300)
        stop.wait(1 if fine else pause)
    os.close(lock)


# ---- the shortcuts ----------------------------------------------------------------
def special_folder(csidl):
    buf = ctypes.create_unicode_buffer(1024)
    ctypes.windll.shell32.SHGetFolderPathW(None, csidl | 0x4000, None, 0, buf)     # 0x4000: also when it is not there yet
    return buf.value


def write_link(folder):
    """The shortcut "colourMatik Engine" in `folder`, through Windows' own Unicode
    interface: the script host's shortcuts cannot hold a user name with a letter
    outside the Windows code page (a Turkish name on an English Windows)."""
    ole = ctypes.OleDLL("ole32")
    guid = lambda s: (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(s).bytes_le)
    text, number = ctypes.c_wchar_p, ctypes.c_int

    def call(obj, index, *args):                        # method number `index` of a COM object
        table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
        return ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, *[type(a) for a in args])(table[index])(obj, *args)
    ole.CoInitialize(None)
    link, file = ctypes.c_void_p(), ctypes.c_void_p()
    ole.CoCreateInstance(guid("00021401-0000-0000-C000-000000000046"), None, 1,
                         guid("000214F9-0000-0000-C000-000000000046"), ctypes.byref(link))       # IShellLinkW
    try:
        call(link, 20, text(os.path.join(ROOT, ".venv", "Scripts", "pythonw.exe")))              # SetPath
        call(link, 11, text(f'-I "{SELF}"'))                                                     # SetArguments
        call(link, 9, text(ROOT))                                                                # SetWorkingDirectory
        call(link, 7, text("Start the colourMatik engine"))                                      # SetDescription
        call(link, 17, text(os.path.join(ROOT, "windows", "setup", "colourMatik.ico")), number(0))
        call(link, 0, ctypes.pointer(guid("0000010B-0000-0000-C000-000000000046")), ctypes.pointer(file))
        try:
            # Beside it, then swapped in: a full disk or a shutdown leaves the old one whole.
            new = os.path.join(folder, LINK + ".new")
            os.makedirs(folder, exist_ok=True)
            call(file, 6, text(new), number(0))                                                  # IPersistFile::Save
            for i in range(10):
                try:
                    os.replace(new, os.path.join(folder, LINK))
                    break
                except OSError:                         # an antivirus program is looking at it
                    if i == 9:
                        raise
                    time.sleep(.5)
        except OSError:                                 # Windows opens whatever lies in Startup
            try:
                os.remove(new)
            except OSError:
                pass
            raise
        finally:
            call(file, 2)
    finally:
        call(link, 2)


def fix_links():
    """Shortcuts written by 2.0.1 and older start the VBScript, and an install that
    came here through updates from 1.8.4 never had the Start menu one, which
    Premiere's panel points at. A Startup shortcut somebody deleted stays deleted."""
    mine, old = SELF.encode("utf-16-le"), "engine-hidden"
    for csidl, always in ((7, False), (2, True)):       # Startup, Programs
        try:
            folder = special_folder(csidl)
            if not folder:
                continue
            path = os.path.join(folder, LINK)
            if os.path.exists(path):
                with open(path, "rb") as f:
                    has = f.read()
                if mine in has and old.encode("utf-16-le") not in has and old.encode() not in has:
                    continue
            elif not always:
                continue
            write_link(folder)
        except Exception as e:
            log(f"could not write the shortcut ({e})")


def main(args):
    how = args[0].lower() if args else ""
    if how == "--links":                                # Setup: into these folders
        for folder in args[1:]:
            write_link(folder)
        return 0
    # Started with admin rights (by Setup or the updater): hand over to the person at
    # the desktop, so the engine has their rights, folders and network drives. That
    # is start-for-user.ps1; it comes back here twice: "--handover" (the task it
    # runs, which must end at once) and "--asuser" (the keeper itself).
    if how == "--handover":
        subprocess.Popen([sys.executable, "-I", SELF, "--asuser"], cwd=ROOT)
        return 0
    if how != "--asuser" and ctypes.windll.shell32.IsUserAnAdmin():
        ps = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), r"System32\WindowsPowerShell\v1.0\powershell.exe")
        try:
            code = subprocess.run([ps, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                                   os.path.join(ROOT, "windows", "start-for-user.ps1")], creationflags=NO_WINDOW).returncode
        except OSError as e:                            # then this keeper keeps the engine itself
            log(f"could not hand over: {e}")
            code = 1
        if code in (0, 2):
            return 0
    keep()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception:
        log(traceback.format_exc())
        if sys.stdout:
            traceback.print_exc(file=sys.stdout)
        sys.exit(1)
