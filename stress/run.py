#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""The stress battery where run.sh cannot go: macOS and Windows.

run.sh reads /proc and puts probes in cgroups with systemd-run; neither exists
on macOS or Windows. This driver runs the same probes, writes the same
results.tsv and ends with the same verdict, reading the memory the way the
guard of D-35 reads it on each system (MEMORY_LIMITS.md M-1):

  Windows  GlobalMemoryStatusEx: the available physical memory, never more than
           the commit still available — Windows has no overcommit
  macOS    kern.memorystatus_level × hw.memsize

Read README.md first. It refuses to start without ZYQ_STRESS=yes.

  ZYQ_STRESS=yes python3 stress/run.py GROUP...

  groups: defaults engines deep swap reserve0 max concurrent doubling files
          admin (needs an administrator: sudo without a password on macOS)
          job   (Windows: each probe in a Job Object of 1 GiB per process, the
                 cgroup of run.sh; it binds this driver too, so it runs last)
          all   (every group but admin and job)

  ZYMBOL_BIN, ZYQ_STRESS_OUT and PT as in run.sh.
  Exit status: 0 no probe failed, 1 one did, 2 could not run.
"""
import ctypes
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PROBES = os.path.join(HERE, "probes")
WIN = sys.platform == "win32"
MAC = sys.platform == "darwin"
MiB = 1 << 20
PT = int(os.environ.get("PT", "300"))
R0 = {"ZYMBOL_MEMORY_RESERVE": "0", "ZYMBOL_MEMORY_RESERVE_MIN": "0"}
ALL = ["defaults", "engines", "deep", "swap", "reserve0", "max", "concurrent", "doubling", "files"]
KNOWN_GROUPS = ("reserve0", "doubling")      # MEMORY_LIMITS.md § 4


# ── reading the system ──────────────────────────────────────────────────────

if WIN:
    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_uint32), ("dwMemoryLoad", ctypes.c_uint32),
                    ("ullTotalPhys", ctypes.c_uint64), ("ullAvailPhys", ctypes.c_uint64),
                    ("ullTotalPageFile", ctypes.c_uint64), ("ullAvailPageFile", ctypes.c_uint64),
                    ("ullTotalVirtual", ctypes.c_uint64), ("ullAvailVirtual", ctypes.c_uint64),
                    ("ullAvailExtendedVirtual", ctypes.c_uint64)]
    K32 = ctypes.WinDLL("kernel32", use_last_error=True)

    def status():
        m = MEMORYSTATUSEX()
        m.dwLength = ctypes.sizeof(m)
        K32.GlobalMemoryStatusEx(ctypes.byref(m))
        return m

    def available():
        m = status()
        return min(m.ullAvailPhys, m.ullAvailPageFile)

    def swap_used():
        m = status()
        return (m.ullTotalPageFile - m.ullTotalPhys) - max(0, m.ullAvailPageFile - m.ullAvailPhys)

    def machine():
        m = status()
        return (f"RAM {m.ullTotalPhys // MiB} MiB, available {m.ullAvailPhys // MiB} MiB; "
                f"commit limit {m.ullTotalPageFile // MiB} MiB, available {m.ullAvailPageFile // MiB} MiB")
elif MAC:
    LIBC = ctypes.CDLL(None)

    def sysctl(name, ctype):
        v, size = ctype(), ctypes.c_size_t(ctypes.sizeof(ctype))
        if LIBC.sysctlbyname(name.encode(), ctypes.byref(v), ctypes.byref(size), None, 0) != 0:
            raise OSError(f"sysctl {name}")
        return v.value

    MEMSIZE = sysctl("hw.memsize", ctypes.c_uint64)

    def available():
        return sysctl("kern.memorystatus_level", ctypes.c_uint32) * MEMSIZE // 100

    def swap_used():
        out = subprocess.run(["sysctl", "-n", "vm.swapusage"], capture_output=True, text=True).stdout
        # total = 2048.00M  used = 0.00M  free = 2048.00M  (encrypted)
        try:
            return int(float(out.split("used = ")[1].split("M")[0]) * MiB)
        except (IndexError, ValueError):
            return 0

    def machine():
        out = subprocess.run(["sysctl", "-n", "vm.swapusage"], capture_output=True, text=True).stdout.strip()
        return (f"RAM {MEMSIZE // MiB} MiB, available {available() // MiB} MiB "
                f"(memorystatus_level × memsize); swap: {out}")
else:
    def meminfo(key):
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith(key + ":"):
                    return int(line.split()[1]) * 1024
        return 0

    def available():
        return meminfo("MemAvailable")

    def swap_used():
        return meminfo("SwapTotal") - meminfo("SwapFree")

    def machine():
        return f"RAM {meminfo('MemTotal') // MiB} MiB, available {available() // MiB} MiB"


# ── the watchdog: the safety net, not the test ──────────────────────────────

class Watch(threading.Thread):
    """Samples every 0.25 s. Under 150 MiB available for 3 s it kills every probe
    it was handed and counts a firing: any firing means the guard FAILED that run."""

    def __init__(self):
        super().__init__(daemon=True)
        self.lock = threading.Lock()
        self.procs = []
        self.fired = 0
        self.min_avail = None
        self.low = 0

    def run(self):
        while True:
            a = available()
            with self.lock:
                self.min_avail = a if self.min_avail is None else min(self.min_avail, a)
                self.low = self.low + 1 if a < 150 * MiB else 0
                if self.low >= 12 and self.procs:
                    self.fired += 1
                    print(f"{time.strftime('%H:%M:%S')} WATCHDOG available={a // MiB}MiB: killing the probes", flush=True)
                    for p in self.procs:
                        try:
                            p.kill()
                        except OSError:
                            pass
                    self.low = 0
            time.sleep(0.25)

    def begin(self, procs):
        with self.lock:
            self.procs, self.min_avail, self.low = list(procs), None, 0
            return self.fired

    def end(self):
        with self.lock:
            self.procs = []
            return self.fired, self.min_avail


# ── one probe ───────────────────────────────────────────────────────────────

def status_of(rc, timed_out):
    """The shell's numbering, so that run.sh and run.py read alike."""
    if timed_out:
        return 124
    if rc < 0:                       # killed by a signal (POSIX)
        return 128 - rc
    return rc


class Battery:
    def __init__(self, out, binary):
        self.out = out
        self.zyoom = os.path.join(out, "zyoom.exe" if WIN else "zyoom")
        shutil.copy2(binary, self.zyoom)
        self.watch = Watch()
        self.watch.start()
        self.group = "-"
        self.rows = []

    def probe(self, name, copies, engine, file, env=None, quiet=False):
        e = dict(os.environ, **(env or {}))
        logs, procs = [], []
        swap0, start = swap_used(), time.time()
        for i in range(1, copies + 1):
            log = open(os.path.join(self.out, f"out_{name}_{i}.log"), "wb")
            logs.append(log)
            procs.append(subprocess.Popen([self.zyoom, "run", engine, os.path.join(PROBES, file)],
                                          cwd=self.out, env=e, stdout=log, stderr=subprocess.STDOUT))
        fired0 = self.watch.begin(procs)
        rcs = []
        for p in procs:
            left = max(1, PT - (time.time() - start))
            try:
                rcs.append(status_of(p.wait(timeout=left), False))
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
                rcs.append(status_of(0, True))
        fired, min_avail = self.watch.end()
        for log in logs:
            log.close()
        wd = fired - fired0
        texts = [self.read(f"out_{name}_{i}.log") for i in range(1, copies + 1)]
        caught = sum("caught" in t for t in texts)
        # a probe killed with no watchdog behind it was killed by the system: on macOS, jetsam
        kills = 0 if wd else sum(rc == 137 for rc in rcs)
        line = (f"{name:<18} rc=[{' '.join(map(str, rcs))}] caught={caught}/{copies} "
                f"{int(time.time() - start):3d}s system_kills={kills} "
                f"min_avail={(min_avail or 0) // MiB:5d}MiB swap_grew={max(0, swap_used() - swap0) // MiB:5d}MiB"
                + (f"  WATCHDOG×{wd}" if wd else ""))
        if not quiet:
            print(line, flush=True)
            for l in [l for l in texts[0].splitlines() if any(k in l for k in ("caught", "error", "built", "released"))][:2]:
                print("    " + l[:170], flush=True)
        self.row(name, " ".join(map(str, rcs)), caught, copies, kills, wd)
        return texts[0]

    def read(self, name):
        with open(os.path.join(self.out, name), "rb") as f:
            text = f.read().decode("utf-8", "replace")
        return re.sub(r"\x1b\[[0-9;]*m", "", text)

    def row(self, name, rcs, caught, copies, kills, wd):
        self.rows.append((self.group, name, rcs, caught, copies, kills, wd))
        with open(os.path.join(self.out, "results.tsv"), "a") as f:
            f.write("\t".join(map(str, self.rows[-1])) + "\n")

    def check(self, name, expected, actual):
        ok = str(expected) == str(actual).strip()
        print(f"{name:<18} {'ok     ' if ok else 'FAILED '} "
              + (str(actual).strip() if ok else f"expected {expected}, got {str(actual).strip()}"), flush=True)
        self.row(name, "check:" + ("ok" if ok else "FAILED"), 0, 0, 0, 0)


# ── the groups ──────────────────────────────────────────────────────────────

def sparse(path, size):
    """A file of `size` bytes that takes no disk: p9 reads it whole. On Windows
    Python's truncate writes the zeros (the CRT's _chsize), which filled a
    runner's disk once: the file is marked sparse and extended by fsutil, and
    checked to be sparse before anything trusts it."""
    try:
        open(path, "wb").close()
        if WIN:
            run = lambda *a: subprocess.run(["fsutil", *a], capture_output=True, text=True)
            if (run("sparse", "setflag", path).returncode != 0
                    or run("file", "seteof", path, str(size)).returncode != 0
                    or "not" in run("sparse", "queryflag", path).stdout.lower()):
                raise OSError("not sparse")
        else:
            with open(path, "r+b") as f:
                f.truncate(size)
        return True
    except OSError:
        try:
            os.remove(path)
        except OSError:
            pass
        return False


def admin(b):
    """Under the administrator's file the user only tightens (M-4)."""
    if WIN:
        path = os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "Zymbol", "zymbol.toml")
        def write(text):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                f.write(text)
        def remove():
            shutil.rmtree(os.path.dirname(path), ignore_errors=True)
        user_env = lambda d: {"APPDATA": d}
    else:
        path = "/etc/zymbol/zymbol.toml"
        if subprocess.run(["sudo", "-n", "true"], capture_output=True).returncode != 0:
            print(f"  skipped: writing {path} needs root without a password")
            return
        def write(text):
            subprocess.run(["sudo", "-n", "mkdir", "-p", "/etc/zymbol"], check=True)
            subprocess.run(["sudo", "-n", "tee", path], input=text.encode(), stdout=subprocess.DEVNULL, check=True)
        def remove():
            subprocess.run(["sudo", "-n", "rm", "-rf", "/etc/zymbol"])
        user_env = lambda d: {"XDG_CONFIG_HOME": d}
    if os.path.exists(path):
        print(f"  skipped: {path} exists, and this never overwrites an administrator's file")
        return

    def reserve(env=None):
        r = subprocess.run([b.zyoom, "run", "--vm", os.path.join(PROBES, "p12_reserve.zy")],
                           cwd=b.out, env=dict(os.environ, **(env or {})), capture_output=True, text=True)
        return (r.stdout + r.stderr).strip().splitlines()[-1:] or [""]

    try:
        write('[memory]\nreserve = "2GiB"\n')
        b.check("admin_reserve", 2147483648, reserve()[0])
        b.check("admin_looser_env", 2147483648, reserve(R0)[0])
        b.check("admin_tighter_env", 3221225472, reserve({"ZYMBOL_MEMORY_RESERVE": "3GiB"})[0])
        user = os.path.join(b.out, "userconf")
        os.makedirs(os.path.join(user, "Zymbol" if WIN else "zymbol"), exist_ok=True)
        with open(os.path.join(user, "Zymbol" if WIN else "zymbol", "zymbol.toml"), "w") as f:
            f.write('[memory]\nreserve = "0B"\nreserve_min = "0B"\n')
        b.check("admin_looser_user", 2147483648, reserve(user_env(user))[0])
        write('[memory]\nmax = "1GiB"\n')
        text = b.probe("admin_max", 1, "--vm", "p3_array_growth.zy", {"ZYMBOL_MEMORY_MAX": "40GiB"})
        b.check("admin_max_wins", "yes", "yes" if "limit of 1 GiB" in text else "no")
        write('[memory]\ncolour = "blue"\n')
        r = subprocess.run([b.zyoom, "run", "--vm", os.path.join(PROBES, "p12_reserve.zy")],
                           cwd=b.out, capture_output=True)
        b.check("admin_unreadable", 2, r.returncode)
    finally:
        remove()


def job(b):
    """Windows: a Job Object limiting each process to 1 GiB of commit — the cgroup
    of run.sh. The driver puts itself in it, so every probe started after is in it."""
    if not WIN:
        print("  skipped: a Job Object is Windows'")
        return

    class BASIC(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", ctypes.c_uint32), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", ctypes.c_uint32),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", ctypes.c_uint32),
                    ("SchedulingClass", ctypes.c_uint32)]

    class IO(ctypes.Structure):
        _fields_ = [(n, ctypes.c_uint64) for n in ("r", "w", "o", "rt", "wt", "ot")]

    class EXTENDED(ctypes.Structure):
        _fields_ = [("Basic", BASIC), ("Io", IO), ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    K32.CreateJobObjectW.restype = ctypes.c_void_p
    K32.GetCurrentProcess.restype = ctypes.c_void_p
    K32.SetInformationJobObject.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
    K32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    h = K32.CreateJobObjectW(None, None)
    info = EXTENDED()
    info.Basic.LimitFlags = 0x100                      # JOB_OBJECT_LIMIT_PROCESS_MEMORY
    info.ProcessMemoryLimit = 1 << 30
    if not (h and K32.SetInformationJobObject(h, 9, ctypes.byref(info), ctypes.sizeof(info))
            and K32.AssignProcessToJobObject(h, K32.GetCurrentProcess())):
        print(f"  could not set up the Job Object (error {ctypes.get_last_error()})")
        b.row("job_setup", "check:FAILED", 0, 0, 0, 0)
        return
    for p in ("p9_read_huge", "p10_split_lines", "p11_file_lines", "p3_array_growth", "p8_text_blocks"):
        b.probe(f"job_{p}", 1, "--vm", f"{p}.zy")
        b.probe(f"job_tw_{p}", 1, "--tw", f"{p}.zy")


def verdict(rows):
    bad = known = slow = 0
    for group, name, rcs, caught, copies, kills, wd in rows:
        why = ""
        if rcs.startswith("check:FAILED"):
            why += " the check did not hold"
        if kills:
            why += f" the system killed {kills}"
        accepted = group in KNOWN_GROUPS or "r0_" in name    # no reserve: MEMORY_LIMITS.md § 4
        if wd and not accepted:
            why += " the watchdog fired"
        if not rcs.startswith("check:") and not wd and not kills:
            odd = [r for r in rcs.split() if r not in ("0", "1", "124")]
            if odd:
                why += f" status {odd[0]}"
        if why:
            print(f"  FAILED  {name:<18}{why}")
            bad += 1
        elif wd:
            print(f"  KNOWN   {name:<18} the watchdog fired: {group}, MEMORY_LIMITS.md § 4")
            known += 1
        elif "124" in rcs.split():
            print(f"  SLOW    {name:<18} PT ran out before it ended")
            slow += 1
    print(f"verdict: {len(rows)} probe(s) and checks, {bad} failed, {known} known, {slow} slow")
    return 1 if bad else 0


def main(args):
    # A Windows console writes cp1252, which has no box-drawing characters:
    # the first `──` ended the run there (2026-12-18).
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    if os.environ.get("ZYQ_STRESS") != "yes":
        print("stress: refused — set ZYQ_STRESS=yes. This takes the machine to the edge of its memory;\n"
              f"        read {HERE}/README.md, and run it on a test machine or where its owner asked.", file=sys.stderr)
        return 2
    if not args:
        print(__doc__, file=sys.stderr)
        return 2
    binary = os.environ.get("ZYMBOL_BIN", os.path.join(HERE, "..", "..", "interpreter", "target", "release",
                                                       "zymbol.exe" if WIN else "zymbol"))
    if not os.path.isfile(binary):
        print(f"stress: no zymbol at {binary}", file=sys.stderr)
        return 2
    groups = []
    for g in args:
        groups += ALL if g == "all" else [g]
    if "job" in groups:                                # it binds the driver: last
        groups = [g for g in groups if g != "job"] + ["job"]
    out = os.environ.get("ZYQ_STRESS_OUT") or tempfile.mkdtemp(prefix="zyq-stress.")
    os.makedirs(out, exist_ok=True)
    b = Battery(out, binary)
    have_sparse = sparse(os.path.join(out, "sparse.bin"), 1 << 40)
    print(f"stress: {time.strftime('%Y-%m-%d %H:%M:%S')}  {sys.platform}  logs in {out}")
    print(f"  {machine()}", flush=True)
    for g in groups:
        print(f"── {g}", flush=True)
        b.group = g
        P = b.probe
        if g == "defaults":
            for p in ("p1_repeat_huge", "p2_string_doubling", "p3_array_growth", "p5_nested_doubling",
                      "p6_random_ints", "p7_random_blocks", "p8_text_blocks"):
                P(f"vm_{p}", 1, "--vm", f"{p}.zy")
        elif g == "engines":
            for p in ("p3_array_growth", "p5_nested_doubling", "p7_random_blocks"):
                P(f"tw_{p}", 1, "--tw", f"{p}.zy")
        elif g == "deep":
            P("vm_deep", 1, "--vm", "deep.zy")
            P("tw_deep", 1, "--tw", "deep.zy")
        elif g == "swap":
            P("swap_p7", 1, "--vm", "p7_random_blocks.zy", {"ZYMBOL_MEMORY_SWAP": "true"})
            P("swap_p8", 1, "--vm", "p8_text_blocks.zy", {"ZYMBOL_MEMORY_SWAP": "true"})
        elif g == "reserve0":
            P("r0_p7", 1, "--vm", "p7_random_blocks.zy", R0)
            P("r0_p8", 1, "--vm", "p8_text_blocks.zy", R0)
            P("r0_tw_p7", 1, "--tw", "p7_random_blocks.zy", R0)
            P("r0_swap_p7", 1, "--vm", "p7_random_blocks.zy", dict(R0, ZYMBOL_MEMORY_SWAP="true"))
        elif g == "max":
            P("max40G_p7", 1, "--vm", "p7_random_blocks.zy", {"ZYMBOL_MEMORY_MAX": "40GiB"})
        elif g == "concurrent":
            P("c8_p7", 8, "--vm", "p7_random_blocks.zy")
            P("c16_p7", 16, "--vm", "p7_random_blocks.zy")
            P("c8_r0_p7", 8, "--vm", "p7_random_blocks.zy", R0)
        elif g == "doubling":
            P("d8_p2", 8, "--vm", "p2_string_doubling.zy")
            P("d8_p5", 8, "--vm", "p5_nested_doubling.zy")
        elif g == "files":
            if have_sparse:
                P("read_huge", 1, "--vm", "p9_read_huge.zy")
                P("tw_read_huge", 1, "--tw", "p9_read_huge.zy")
            else:
                print("  p9 skipped: no sparse file on this file system")
            P("split", 1, "--vm", "p10_split_lines.zy")
            P("tw_split", 1, "--tw", "p10_split_lines.zy")
        elif g == "admin":
            admin(b)
        elif g == "job":
            job(b)
        else:
            print(f"  unknown group {g}")
    print(f"watchdog: {'fired ' + str(b.watch.fired) + ' time(s)' if b.watch.fired else 'never fired'}")
    return verdict(b.rows)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
