#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""One probe on macOS, the system read every 0.25 s, and the kernel's reason
if it kills it.

On GitHub's macOS runners p8 (blocks of one repeated letter) was killed by the
system in 30 s with kern.memorystatus_level still at 80 % and no pressure
warning (2026-12-18, after D-38). This prints what the guard reads — the level
and the pressure — beside what vm_stat says of the compressor and what the
process occupies, and then the unified log's memorystatus lines: jetsam names
its reason (vm-compressor-space-shortage, per-process-limit, …).

  ZYQ_STRESS=yes python3 stress/trace_mac.py ENGINE PROBE
"""
import ctypes
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
LIBC = ctypes.CDLL(None)


def sysctl_int(name):
    v, size = ctypes.c_int64(0), ctypes.c_size_t(8)
    if LIBC.sysctlbyname(name.encode(), ctypes.byref(v), ctypes.byref(size), None, 0) != 0:
        return None
    return v.value if size.value == 8 else ctypes.c_int32(v.value & 0xFFFFFFFF).value


def vm_stat():
    out = subprocess.run(["vm_stat"], capture_output=True, text=True).stdout
    page = int(re.search(r"page size of (\d+)", out).group(1))
    v = {m.group(1): int(m.group(2)) * page for m in re.finditer(r'^"?([^":]+)"?:\s+(\d+)\.', out, re.M)}
    return v


def main(engine, probe):
    if os.environ.get("ZYQ_STRESS") != "yes":
        print("trace_mac: refused — set ZYQ_STRESS=yes", file=sys.stderr)
        return 2
    binary = os.environ["ZYMBOL_BIN"]
    out = os.environ.get("ZYQ_STRESS_OUT", "/tmp")
    os.makedirs(out, exist_ok=True)
    memsize = sysctl_int("hw.memsize")
    MiB = 1 << 20
    t0 = time.time()
    since = time.strftime("%Y-%m-%d %H:%M:%S")
    log = open(os.path.join(out, "trace_mac.log"), "wb")
    p = subprocess.Popen([binary, "run", engine, os.path.join(HERE, "probes", probe)],
                         cwd=out, stdout=log, stderr=subprocess.STDOUT)
    print(f"── {engine} {probe}: RAM {memsize // MiB} MiB")
    print("     t   level press   free  inact  spec  purg  compr_occ  compressed  swapouts |   rss    (MiB)")
    rows = []
    while p.poll() is None and time.time() - t0 < 300:
        v = vm_stat()
        rss = subprocess.run(["ps", "-o", "rss=", "-p", str(p.pid)], capture_output=True, text=True).stdout.strip()
        rows.append((time.time() - t0, sysctl_int("kern.memorystatus_level"),
                     sysctl_int("kern.memorystatus_vm_pressure_level"),
                     v.get("Pages free", 0), v.get("Pages inactive", 0), v.get("Pages speculative", 0),
                     v.get("Pages purgeable", 0), v.get("Pages occupied by compressor", 0),
                     v.get("Pages stored in compressor", 0), v.get("Swapouts", 0),
                     int(rss) * 1024 if rss.isdigit() else 0))
        time.sleep(0.25)
    if p.poll() is None:
        p.kill()
    p.wait()
    log.close()
    for r in (rows if len(rows) <= 40 else rows[:5] + rows[-35:]):
        print(f"  {r[0]:5.1f} {r[1]!s:>5} {r[2]!s:>5} {r[3] // MiB:6d} {r[4] // MiB:6d} {r[5] // MiB:5d} "
              f"{r[6] // MiB:5d} {r[7] // MiB:10d} {r[8] // MiB:11d} {r[9] // MiB:9d} | {r[10] // MiB:6d}")
    with open(os.path.join(out, "trace_mac.log"), "rb") as f:
        said = f.read().decode("utf-8", "replace").strip().splitlines()
    print(f"   status {p.returncode}; says: {said[-2:] if said else 'nothing'}")
    time.sleep(2)
    jl = subprocess.run(["log", "show", "--style", "compact", "--start", since, "--predicate",
                         'eventMessage CONTAINS[c] "memorystatus" OR eventMessage CONTAINS[c] "jetsam" '
                         'OR eventMessage CONTAINS[c] "compressor"'],
                        capture_output=True, text=True).stdout.splitlines()
    print(f"   unified log, {len(jl)} lines on memorystatus/jetsam/compressor; the last 25:")
    for line in jl[-25:]:
        print("     " + line[:230])
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    sys.exit(main(*sys.argv[1:]))
