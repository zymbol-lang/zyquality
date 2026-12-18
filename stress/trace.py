#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""One probe inside a cgroup of its own, its memory.stat read every 20 ms.

What the guard of D-35 sees of a cgroup is
    room = memory.max − (memory.current − inactive_file)
on the assumption that the kernel reclaims inactive page cache before it kills
anything (MEMORY_LIMITS.md M-1). A page the program has just written and the
kernel has not written out yet is page cache too, but it cannot be reclaimed
until it is written: this prints both rooms side by side, the guard's and one
that does not count dirty pages as reclaimable, to see which one the kernel
kept when it killed.

Needs root without a password (it makes a system scope with systemd-run).

ZYQ_TRACE_STAT=0 reads memory.current alone. Reading memory.stat makes the
kernel flush the cgroup's statistics, which it otherwise does lazily, so a
trace that reads it may change what the guard reads: traced, p11 was caught
28 times of 28; untraced, in the battery, it was killed in 13 runs of 13 (the
VM in 12, the tree-walker in 1).

  ZYQ_STRESS=yes python3 stress/trace.py ENGINE PROBE [LIMIT]   e.g. --vm p11_file_lines.zy 1G
"""
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
MiB = 1 << 20
FIELDS = ("anon", "file", "active_file", "inactive_file", "file_dirty", "file_writeback")


READ_STAT = os.environ.get("ZYQ_TRACE_STAT", "1") != "0"


def stat(d):
    out = {}
    try:
        if READ_STAT:
            with open(f"{d}/memory.stat") as f:
                for line in f:
                    k, v = line.split()
                    if k in FIELDS:
                        out[k] = int(v)
        with open(f"{d}/memory.current") as f:
            out["current"] = int(f.read())
    except (OSError, ValueError):
        return None
    return out


def main(engine, probe, limit="1G"):
    if os.environ.get("ZYQ_STRESS") != "yes":
        print("trace: refused — set ZYQ_STRESS=yes", file=sys.stderr)
        return 2
    binary = os.environ.get("ZYMBOL_BIN", os.path.join(HERE, "..", "..", "interpreter", "target", "release", "zymbol"))
    out = os.environ.get("ZYQ_STRESS_OUT", "/tmp")
    os.makedirs(out, exist_ok=True)
    unit = f"zytrace-{os.getpid()}"
    max_bytes = int(limit[:-1]) << {"G": 30, "M": 20}[limit[-1]]
    log = open(os.path.join(out, f"trace_{unit}.log"), "wb")
    p = subprocess.Popen(["sudo", "-n", "systemd-run", "--scope", "-q", f"--unit={unit}",
                          "-p", f"MemoryMax={limit}", "-p", "MemorySwapMax=0",
                          "timeout", os.environ.get("PT", "300"), binary, "run", engine,
                          os.path.join(HERE, "probes", probe)],
                         cwd=out, stdout=log, stderr=subprocess.STDOUT)
    d = f"/sys/fs/cgroup/system.slice/{unit}.scope"
    samples, t0 = [], time.time()
    while p.poll() is None:
        s = stat(d)
        if s:
            samples.append((time.time() - t0, s))
        time.sleep(0.02)
    log.close()
    rc = p.returncode
    with open(os.path.join(out, f"trace_{unit}.log"), "rb") as f:
        text = f.read().decode("utf-8", "replace").strip()

    def rooms(s):
        guard = max_bytes - max(0, s["current"] - s.get("inactive_file", 0))
        clean = max(0, s.get("inactive_file", 0) - s.get("file_dirty", 0) - s.get("file_writeback", 0))
        honest = max_bytes - max(0, s["current"] - clean)
        return guard, honest

    print(f"── {engine} {probe} in {limit}{'' if READ_STAT else ', memory.stat NOT read'}: status {rc}, {len(samples)} samples over {time.time() - t0:.1f} s")
    for line in text.splitlines()[-3:]:
        print(f"   says: {line[:200]}")
    print("     t(s)  current     anon     file inactive    dirty writebk | room:guard  room:clean  (MiB)")
    pick = samples if len(samples) <= 24 else samples[:4] + samples[-20:]
    for t, s in pick:
        g, h = rooms(s)
        print(f"   {t:6.2f} {s['current'] // MiB:8d} {s.get('anon', 0) // MiB:8d} {s.get('file', 0) // MiB:8d} "
              f"{s.get('inactive_file', 0) // MiB:8d} {s.get('file_dirty', 0) // MiB:8d} "
              f"{s.get('file_writeback', 0) // MiB:7d} | {g // MiB:10d} {h // MiB:11d}")
    if samples:
        mg = min(rooms(s)[0] for _, s in samples)
        mh = min(rooms(s)[1] for _, s in samples)
        md = max(s.get("file_dirty", 0) for _, s in samples)
        print(f"   lowest room the guard saw {mg // MiB} MiB, lowest clean room {mh // MiB} MiB, most dirty {md // MiB} MiB")
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    sys.exit(main(*sys.argv[1:]))
