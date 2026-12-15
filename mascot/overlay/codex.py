"""Codex as her guest (the `codex` setting): when Claude Code calls OpenAI's
Codex CLI (a wrapper script, a shell, a subagent, in the background), a
little guest floats beside her until the call is done (effects.guest).

Which calls: a `codex.exe` under her own Claude Code, found by the process
list (`Watch.scan`, about once a second): every route ends in that process,
whatever the command that started it says. Names are kept per pid, so a
scan reads only new processes (0.1 ms against 10-16 ms for a Toolhelp
snapshot of ~400). Each Codex process is told apart once, by its command
line (`is_call`): `exec`, `review`, `resume`, `fork` or none (its own
terminal UI) run a model; `app-server`, `mcp-server`, `login` and the rest
do not (a wrapper reading the limits must not summon her guest). Its own
children (node_repl, computer use, ultra's subagents) are its own: below
the first codex.exe nothing more is looked for. The Codex desktop app's
processes are not under Claude Code, so they never count.

Whether a call failed: each call is held open (`hold`, SYNCHRONIZE) from
when it is first seen, so its exit code can be read once it is gone; a
call that counted and ended other than 0 (signed out, at its limit, an
error, stopped) and was the last to end makes the visit a failed one
(`failed`; a retry that works puts it right): her guest leaves flustered
and her card says so.

What a pid says is trusted only while the scans run on: after a gap
(hidden, the screen dark or locked, the setting off: `GAP_S`) every fact
is asked again, and a call's start time is checked at every scan, so a pid
Windows gave to another program is never taken for Codex. A call whose
launcher exited before the first scan saw it (`start /b codex ...`) has no
parent left to trace and is not seen: a known limit.

Codex's limits: the 5-hour and weekly windows, from `codex app-server`
(JSON-RPC on stdio: initialize, initialized, account/rateLimits/read),
started from a codex.exe seen under her Claude Code, a call or not (Codex
as an MCP server is one: its own path, as the Store app's folder cannot be
listed and changes with every update). Read after a
call ends, every READ_EVERY_S while one runs and on hover when older
than that (`stale`), not more often than READ_EVERY_S across every
mascot, on a thread, into FILE in the mascot folder {exe, at, plan, fiveHour, weekly}
(each window {percent, resetsAt (epoch s)}). Nothing in ~/.codex is read
here: Codex reads its own sign-in.
"""

import ctypes
import json
import os
import subprocess
import threading
import time
from ctypes import wintypes

FILE = "codex.json"
EXE = "codex.exe"
SEEN_S = 1.0  # a Codex process counts once it has run this long (a blip does not)
LINGER_S = 1.5  # one call ending and the next starting this soon: the same visit
READ_EVERY_S = 60  # Codex's limits are read at most this often, across mascots
READ_TIMEOUT_S = 10
RESET_FROM = 70  # a window this used (%) says when it resets on her card
GAP_S = 5.0  # scans this far apart: every pid's facts are asked again

# Codex's own commands: those that run a model, and those that do not
# (from `codex --help`, codex-cli 0.178.0-alpha.5, and earlier ones'). A
# word it does not know is taken for a prompt to its terminal UI, so a new
# command of Codex's counts as a call until it is added here.
CALLS = {"exec", "e", "review", "resume", "fork"}
OTHERS = {"app-server", "mcp-server", "mcp", "login", "logout", "completion", "sandbox", "debug", "apply", "a",
          "cloud", "features", "help", "proto", "generate-ts", "generate-json-schema", "agents", "plugin",
          "remote-control", "app", "update", "doctor", "queue", "archive", "delete", "unarchive",
          "migrate-rollouts", "migrate-nfs-db", "exec-server"}
# Options before the command that take a value (the next word is not it).
VALUED = {"-c", "--config", "-m", "--model", "-p", "--profile", "-s", "--sandbox", "-a", "--ask-for-approval",
          "-C", "--cd", "-i", "--image", "--add-dir", "--enable", "--disable", "--local-provider", "--oss-provider",
          "--remote", "--remote-auth-token-env", "--env"}
# Options that only print something.
PRINTS = {"-h", "--help", "-V", "--version"}


def is_call(argv):
    """Whether Codex run with `argv` (its words, its own name first) asks a
    model something: a command in CALLS, or none (its own terminal UI,
    perhaps with a prompt)."""
    words = iter(argv[1:])
    for word in words:
        if word in PRINTS:
            return False
        if word in VALUED:
            next(words, None)
            continue
        if word.startswith("-"):
            continue
        if word in CALLS:  # unless it is only asked for its help
            return not any(rest in PRINTS for rest in words)
        return word not in OTHERS  # a prompt for its terminal UI, or a command of its own
    return True


# ---------------------------------------------------------- Windows


def _api():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                  ctypes.POINTER(wintypes.DWORD))
    kernel.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (ctypes.POINTER(wintypes.FILETIME),) * 4
    kernel.LocalFree.argtypes = (ctypes.c_void_p,)
    kernel.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    psapi = ctypes.WinDLL("psapi")
    psapi.EnumProcesses.argtypes = (ctypes.POINTER(wintypes.DWORD), wintypes.DWORD, ctypes.POINTER(wintypes.DWORD))
    ntdll = ctypes.WinDLL("ntdll")
    ntdll.NtQueryInformationProcess.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.ULONG,
                                                ctypes.POINTER(wintypes.ULONG))
    shell = ctypes.WinDLL("shell32")
    shell.CommandLineToArgvW.restype = ctypes.POINTER(wintypes.LPWSTR)
    shell.CommandLineToArgvW.argtypes = (wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int))
    return kernel, psapi, ntdll, shell


API = _api() if os.name == "nt" else None
QUERY = 0x1000  # PROCESS_QUERY_LIMITED_INFORMATION
SYNCHRONIZE = 0x00100000
STILL_ACTIVE = 259


class _Basic(ctypes.Structure):  # PROCESS_BASIC_INFORMATION
    _fields_ = [("ExitStatus", ctypes.c_void_p), ("PebBaseAddress", ctypes.c_void_p),
                ("AffinityMask", ctypes.c_void_p), ("BasePriority", ctypes.c_void_p),
                ("UniqueProcessId", ctypes.c_void_p), ("InheritedFromUniqueProcessId", ctypes.c_void_p)]


class _Text(ctypes.Structure):  # UNICODE_STRING
    _fields_ = [("Length", wintypes.USHORT), ("MaximumLength", wintypes.USHORT), ("Buffer", ctypes.c_void_p)]


def pids(n=1024):
    """Every process id now ([] off Windows); `n` slots to start with."""
    if not API:
        return []
    while True:
        found = (wintypes.DWORD * n)()
        got = wintypes.DWORD()
        if not API[1].EnumProcesses(found, ctypes.sizeof(found), ctypes.byref(got)):
            return []
        if got.value < ctypes.sizeof(found):
            return found[:got.value // 4]
        n *= 2


class _Open:
    """A process opened to be asked about; `handle` None when it cannot be."""

    def __init__(self, pid):
        self.handle = API[0].OpenProcess(QUERY, False, pid) if API and pid else None

    def __enter__(self):
        return self.handle

    def __exit__(self, *_):
        if self.handle:
            API[0].CloseHandle(self.handle)


def facts(pid):
    """(image path, parent pid, start time) of a process, None where it
    cannot be asked (gone, or not ours to ask)."""
    with _Open(pid) as handle:
        if not handle:
            return None
        kernel, _, ntdll, _ = API
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        image = buf.value if kernel.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)) else ""
        basic = _Basic()
        parent = None
        if ntdll.NtQueryInformationProcess(handle, 0, ctypes.byref(basic), ctypes.sizeof(basic), None) == 0:
            parent = basic.InheritedFromUniqueProcessId or 0
        times = [wintypes.FILETIME() for _ in range(4)]
        started = None
        if kernel.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
            started = times[0].dwHighDateTime << 32 | times[0].dwLowDateTime
        return image, parent, started


class Held:
    """A process kept open, so its exit code can be read after it is gone
    (Windows keeps an exited process's code while a handle is open)."""

    def __init__(self, pid):
        self.handle = API[0].OpenProcess(QUERY | SYNCHRONIZE, False, pid) if API and pid else None

    def code(self):
        """Its exit code; None while it runs or when it cannot be read."""
        if not self.handle:
            return None
        code = wintypes.DWORD()
        if not API[0].GetExitCodeProcess(self.handle, ctypes.byref(code)) or code.value == STILL_ACTIVE:
            return None
        return code.value

    def close(self):
        if self.handle:
            API[0].CloseHandle(self.handle)
            self.handle = None


def filetime_ms(filetime):
    """A Windows FILETIME (100 ns since 1601) as epoch ms."""
    return (filetime - 116_444_736_000_000_000) / 10_000


def command_line(pid):
    """A process's words (CommandLineToArgvW's), [] when they cannot be read."""
    with _Open(pid) as handle:
        if not handle:
            return []
        _, _, ntdll, shell = API
        size = wintypes.ULONG(0)
        ntdll.NtQueryInformationProcess(handle, 60, None, 0, ctypes.byref(size))  # ProcessCommandLineInformation
        if not size.value:
            return []
        buf = ctypes.create_string_buffer(size.value)
        if ntdll.NtQueryInformationProcess(handle, 60, buf, size, ctypes.byref(size)) != 0:
            return []
        text = _Text.from_buffer(buf)
        line = ctypes.wstring_at(text.Buffer, text.Length // 2)
    count = ctypes.c_int()
    words = shell.CommandLineToArgvW(line, ctypes.byref(count))
    if not words:
        return []
    try:
        return [words[i] for i in range(count.value)]
    finally:
        API[0].LocalFree(words)


# ---------------------------------------------------------- the watch


class Watch:
    """Codex calls under one Claude Code (`parent`, its pid). `scan` once a
    second or so says whether a call runs; the guest's comings and goings
    are `since` and `ended` (monotonic s), and `started_ms` when the
    earliest call running began (epoch ms, for the card). `exe` is the last
    codex.exe seen under her Claude Code, a call or not (for its limits).

    `failed`: the last call of this visit to end ended other than 0.

    `list_pids`, `ask` (pid -> facts), `words` (pid -> argv) and `hold`
    (pid -> something with code() and close(), as Held) are the system's,
    stand-ins in tests."""

    def __init__(self, parent, list_pids=pids, ask=facts, words=command_line, clock=time.monotonic, hold=Held):
        self.parent = parent
        self.list_pids, self.ask, self.words, self.clock, self.hold = list_pids, ask, words, clock, hold
        self.held = {}  # codex pid -> its Held, from when it is first seen until it is gone
        self.counted = set()  # calls seen long enough to count (only those can fail the visit)
        self.failed = False
        self.known = {}  # pid -> (image, parent, started), or None when it cannot be asked
        self.calls = {}  # codex pid -> whether it is a call under her Claude Code
        self.first = {}  # codex pid -> when it was first seen (monotonic s)
        self.since = None  # the guest came (a call running, or lingering)
        self.ended = None  # the last call ended (None while one runs)
        self.exe = None
        self.started_ms = None
        self._parent_started = None
        self._scanned = None  # when running() last ran (monotonic s)

    def _drop(self, pid):
        """Forgets a pid (gone, or another program's now); a call held open
        is let go without its code counting."""
        self.known.pop(pid, None)
        self.calls.pop(pid, None)
        self.first.pop(pid, None)
        self.counted.discard(pid)
        held = self.held.pop(pid, None)
        if held:
            held.close()

    def _reset(self):
        """Every fact asked again at the next scan."""
        for pid in list(self.known) + list(self.held):
            self._drop(pid)
        self._parent_started = None

    def _under(self, pid):
        """Whether `pid` descends from her Claude Code: parent links, each
        parent started before its child (a pid used again is not a parent)."""
        seen = set()
        while pid and pid not in seen and len(seen) < 32:
            seen.add(pid)
            me = self.known.get(pid)
            if me is None:
                return False
            parent = me[1]
            if parent == self.parent:
                started = self._parent_started
                return started is None or me[2] is None or started <= me[2]
            up = self.known.get(parent)
            if up is None or (up[2] and me[2] and up[2] > me[2]):
                return False
            pid = parent
        return False

    def running(self):
        """The pids of Codex calls under her Claude Code that run now, seen
        long enough to count."""
        now = self.clock()
        if self._scanned is not None and now - self._scanned > GAP_S:
            self._reset()  # a pid may have ended and been given to another program meanwhile
        self._scanned = now
        live = list(self.list_pids())
        alive = set(live)
        for pid in list(self.known):
            if pid not in alive and pid not in self.held:
                self._drop(pid)
        for pid in [pid for pid, call in self.calls.items() if call and pid in alive]:
            # A call's pid given to another program between two scans: its
            # start time says so.
            fresh = self.ask(pid)
            if not fresh or fresh[2] != self.known[pid][2]:
                self._drop(pid)
                alive.discard(pid)
                live.remove(pid)
        for pid in list(self.held):
            if pid not in alive:
                code = self.held[pid].code()
                if pid in self.counted:  # the last call to end says how the visit went
                    self.failed = code not in (None, 0)
                self._drop(pid)
        for pid in live:
            if pid not in self.known:
                self.known[pid] = self.ask(pid)
        if self._parent_started is None and self.known.get(self.parent):
            self._parent_started = self.known[self.parent][2]
        out = []
        for pid in live:
            me = self.known.get(pid)
            if not me or os.path.basename(me[0]).lower() != EXE:
                continue
            if pid not in self.calls:
                # Codex's own children stay its own: only the topmost counts.
                parent = self.known.get(me[1])
                inside = bool(parent) and os.path.basename(parent[0]).lower() == EXE
                under = not inside and self._under(pid)
                self.calls[pid] = under and is_call(self.words(pid))
                self.first[pid] = now
                if under:
                    self.exe = me[0]  # a call or not (an MCP server): its limits can be read with it
                if self.calls[pid]:
                    self.held[pid] = self.hold(pid)
            if self.calls[pid] and now - self.first[pid] >= SEEN_S:
                out.append(pid)
                self.counted.add(pid)
        starts = [self.known[pid][2] for pid in out if self.known[pid][2]]
        self.started_ms = filetime_ms(min(starts)) if starts else None
        return out

    def scan(self, also=False):
        """Whether her guest is there, after a look at the processes; `also`
        a call the mod saw (Codex as an MCP server's tool)."""
        now = self.clock()
        if self.running() or also:
            if self.since is None:
                self.since, self.failed = now, False
            self.ended = None
        elif self.since is not None and self.ended is None:
            self.ended = now
        if self.ended is not None and now - self.ended >= LINGER_S:
            self.since = None  # gone: the overlay plays its goodbye from `ended`
        return self.since is not None and self.ended is None

    def forget(self):
        """Hidden or turned off: no guest, and nothing it knew trusted (the
        next scan asks again, after a gap of any length)."""
        self.since = self.ended = self.started_ms = None
        self.failed = False
        self._reset()
        self._scanned = None


# ---------------------------------------------------------- its limits


def read_file(path):
    """codex.json's object, {} when there is none."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_file(path, data):
    """Writes the file whole and swaps it in; False when Windows would not
    (another mascot reading it at that moment), the temp file gone too."""
    temp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        with open(temp, "w", encoding="utf-8") as f:
            json.dump(data, f)
        for attempt in range(2):
            try:
                os.replace(temp, path)
                return True
            except PermissionError:
                if attempt == 0:
                    time.sleep(0.05)
    except OSError:
        pass
    try:
        os.remove(temp)
    except OSError:
        pass
    return False


def window_of(w):
    """A limit window from app-server's answer, as the file keeps it."""
    if isinstance(w, dict) and isinstance(w.get("usedPercent"), (int, float)):
        reset = w.get("resetsAt")
        return {"percent": w["usedPercent"], "resetsAt": reset if isinstance(reset, (int, float)) else None}
    return None


def limits_of(result):
    """The plan and its two windows from account/rateLimits/read's result,
    nothing else of the account."""
    rl = (result or {}).get("rateLimits") or {}
    plan = rl.get("planType")
    return {"plan": plan if isinstance(plan, str) else None, "fiveHour": window_of(rl.get("primary")),
            "weekly": window_of(rl.get("secondary"))}


def ask_limits(exe, timeout=READ_TIMEOUT_S, start=None):
    """Codex's limits from `codex app-server`, or None (no answer in
    `timeout` s, not signed in, gone). `start` runs the server (tests)."""
    start = start or (lambda: subprocess.Popen(
        [exe, "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)))
    try:
        child = start()
    except OSError:
        return None
    answer = {}

    def talk():
        try:
            for message in ({"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "mascot", "version": "1"}}},
                            {"method": "initialized"}, {"id": 2, "method": "account/rateLimits/read"}):
                child.stdin.write((json.dumps(message) + "\n").encode())
            child.stdin.flush()
            for line in child.stdout:
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                if isinstance(message, dict) and message.get("id") == 2:
                    if isinstance(message.get("result"), dict):
                        answer["limits"] = limits_of(message["result"])
                    return
        except (OSError, ValueError):
            pass

    talker = threading.Thread(target=talk, daemon=True)
    talker.start()
    talker.join(timeout)
    try:
        child.kill()
    except OSError:
        pass
    return answer.get("limits")


def refresh(path, exe, now=time.time, ask=ask_limits):
    """Reads Codex's limits into the file at `path` unless one was read
    within READ_EVERY_S (by any mascot); True when it read them."""
    known = read_file(path)
    at = known.get("at")
    if not exe or (isinstance(at, (int, float)) and now() - at < READ_EVERY_S):
        return False
    # Taken at once, so the other mascots skip it while this one asks.
    write_file(path, {**known, "at": now(), "exe": exe})
    limits = ask(exe)
    if limits:
        write_file(path, {"exe": exe, "at": now(), **limits})
    return limits is not None


def near(limits, now_s, bar):
    """Whether a window of `limits` (as the file keeps them) is at `bar`%
    or more and has not reset yet."""
    for name in ("fiveHour", "weekly"):
        w = limits.get(name)
        if isinstance(w, dict) and isinstance(w.get("percent"), (int, float)) and w["percent"] >= bar:
            if not w.get("resetsAt") or w["resetsAt"] > now_s:
                return True
    return False


def stale(limits, now_s):
    """Whether `limits` (as the file keeps them) were read over
    READ_EVERY_S ago, or never: worth asking again."""
    at = (limits or {}).get("at")
    return not isinstance(at, (int, float)) or now_s - at >= READ_EVERY_S


def fmt_reset(epoch_s, now_s):
    """When a window resets, in local time, as her card says it for
    Claude's limits: resets 21:40 within 20 hours, else resets Sat 13:39."""
    when = time.localtime(epoch_s)
    return time.strftime("resets %H:%M" if epoch_s - now_s < 20 * 3600 else "resets %a %H:%M", when)


def card_line(limits, running_since_ms, now_ms, failed=False):
    """Her card's Codex line: how long a call has run, or that the last
    one failed, and how much of each window is used, said in so many
    words (Codex's own pages count what is left: a bare "5h 24%" read as
    the opposite). A window that has reset counts for nothing; one past
    RESET_FROM says when it resets. None with nothing to say."""
    doing = None
    if running_since_ms is not None:
        seconds = max(0, round((now_ms - running_since_ms) / 1000))
        doing = f"thinking {seconds // 60}m {seconds % 60:02d}s" if seconds >= 60 else f"thinking {seconds}s"
    elif failed:
        doing = "last call failed"
    windows = []
    for name, label in (("fiveHour", "5h"), ("weekly", "week")):
        w = (limits or {}).get(name)
        if isinstance(w, dict) and isinstance(w.get("percent"), (int, float)):
            reset = w.get("resetsAt")
            gone = isinstance(reset, (int, float)) and reset * 1000 <= now_ms
            used = 0 if gone else round(w["percent"])
            part = f"{label} {used}%"
            if used >= RESET_FROM and isinstance(reset, (int, float)):
                part += f" ({fmt_reset(reset, now_ms / 1000)})"
            windows.append(part)
    use = " \u00b7 ".join(windows)
    if doing and use:
        return f"Codex: {doing} \u00b7 used {use}"
    if doing:
        return f"Codex: {doing}"
    return f"Codex used: {use}" if use else None
