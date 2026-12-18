# stress/ — the memory guard against a machine's last byte

The probes here grow without end. They are run **uncapped**: no cgroup, no
`ulimit`, nothing between them and every byte of RAM and swap but the guard of
D-35 (`zymbol-design/MEMORY_LIMITS.md`). That is the question they ask: does
the guard stop a program before the machine stops? Before D-35 the answer was
no. On a Raspberry Pi, `arr = arr$+ i` in `@ { }` **rebooted it** within two
minutes.

So this is **not a suite**. It is not in `suites.toml`, and `zyq suite` never
runs it. A gate that brought the machine running it to the edge of its memory
would be a gate nobody could run on the machine they work on.

## The rules

- **It refuses to start without `ZYQ_STRESS=yes`.** Run it on a test machine
  (the Raspberry Pi), or on a workstation only when its owner has asked for it.
  The x86 runs of 2026-12-16 were at the author's request.
- **A watchdog runs beside every probe** (`watchdog.sh`). It kills the probes
  if the system falls under 150 MiB available for 3 s or under 512 MiB of free
  swap. It is the safety net, not the test: **a line in its log means the
  guard failed that run**, and the machine survived to say so.
- **The binary is copied as `zyoom`.** The watchdog kills that name exactly
  (`pkill -x`), never by pattern: a `pkill -f zymbol` would take the editor's
  language server with it, and the shell that ran it.
- **Every wait has a bound.** A probe is stopped after `PT` seconds (300), and
  every loop that waits for a process gives up. One that did not hung a
  session once.
- **Run one group at a time.** Each takes a few minutes, and a machine under
  this kind of pressure is slow to answer anything else.
- **Or run it where nothing else lives.** `interpreter/.github/workflows/stress.yml`
  runs it on GitHub's runners — throwaway machines with a kernel of their own,
  where the worst a failed guard can do is lose the runner. It starts on a push
  whose message carries `[stress]`, or by hand once the workflow is on `main`.

## Use

```bash
ZYQ_STRESS=yes stress/run.sh defaults            # one group
ZYQ_STRESS=yes stress/run.sh reserve0 idle       # several, in order
ZYQ_STRESS=yes stress/run.sh all                 # every group, 20–40 minutes
ZYQ_STRESS=yes stress/run.sh admin               # needs sudo without a password
```

`ZYMBOL_BIN` picks the binary (default: `../interpreter/target/release/zymbol`).
`ZYQ_STRESS_OUT` picks where the logs go (default: a new directory under `$TMPDIR`).
`PT` sets the seconds a probe may run. `ZYQ_STRESS_CG` replaces the command
that puts a probe in a cgroup of 1 GiB: a GitHub runner has no user manager for
`systemd-run --user`, so the workflow passes `sudo systemd-run --scope …`.
Linux only: it reads `/proc`.

The run ends with a **verdict** and an exit status: 0 when no probe failed, 1
when one did, 2 when it could not run. A probe fails when the kernel killed a
process during it, when the watchdog fired outside `reserve0` and `doubling`,
when a copy ended with a status other than 0, 1 or 124, or when a check of
`admin` did not hold. The watchdog firing in `reserve0` or `doubling` is
**KNOWN**: those are the limits MEMORY_LIMITS.md § 4 accepts. A probe stopped by
`PT` is **SLOW**, not a failure.

The watchdog watches the swap only on a machine with 1 GiB of it or more: with
none, "under 512 MiB free" holds from the start.

### macOS and Windows: `run.py`

`run.sh` reads `/proc` and makes cgroups with `systemd-run`; neither exists on
macOS or Windows. `run.py` (Python 3, nothing to install) runs the same probes,
writes the same `results.tsv` and ends with the same verdict, reading the memory
as the guard reads it there: on Windows the available physical memory, never
more than the commit still available; on macOS `kern.memorystatus_level` times
`hw.memsize`. Its watchdog kills the probes it started — it holds their
handles, so it needs no name — under 150 MiB available for 3 s.

```bash
ZYQ_STRESS=yes python3 stress/run.py all admin        # macOS
ZYQ_STRESS=yes python stress/run.py all admin job     # Windows, as administrator
```

It has no `idle` (the kernel writing out another program's pages is a Linux
question) and no `cgroup`. On Windows it has **`job`** instead: each probe in a
Job Object limiting every process to 1 GiB of commit, the wall an administrator
sets there. The driver puts itself in the Job Object, so `job` always runs
last. A probe killed with no watchdog behind it — on macOS, by jetsam — counts
as `system_kills`, the `oom_kills` of `run.sh`.

Each run prints one line per probe:

```
r0_p7   rc=[0] caught=1/1  60s oom_kills=0 min_avail=  906MiB min_swapfree= 9674MiB swap_pushed=  974MiB
    caught at block 842: ##Memory(out of memory: the next step, 32 MiB more, would leave the system 0 B, …)
```

The fields:

- **`rc`** — each copy's exit status. 0 means it caught `##Memory`; 1 is the
  guard's hard stop (`error: out of memory: … — stopped`); 124 means `PT` ran
  out first; 137 means something killed it (the watchdog or the kernel).
- **`caught`** — how many copies printed their `:!` line.
- **`oom_kills`** — how many processes the kernel's OOM killer killed during the
  run. Anything but 0 is a failure, whoever it killed.
- **`min_avail`** and **`min_swapfree`** — the lowest available RAM and free
  swap the system saw.
- **`swap_pushed`** — how much swap filled up during the run. It counts every
  program's pages: the kernel writes out the coldest pages of the whole
  machine.

The last two lines give the watchdog's verdict and the boot id. If the boot id
changed between runs, the machine restarted.

## The groups

| Group | What it asks |
|---|---|
| `defaults` | p1–p8 in the VM with the defaults: a reserve of max(256 MiB, 10 % of the RAM), the swap not counted |
| `engines` | p3, p5, p7 in the tree-walker, which grows slower and is read less often |
| `deep` | ten million levels of nesting, built and let go (GLB-154); harmless, a check of the scripts themselves |
| `swap` | the swap on disk counted as available (`ZYMBOL_MEMORY_SWAP=true`) |
| `reserve0` | no reserve at all: where only the swap the system pays (M-1) stops a program; the tree-walker; reserve 0 with the swap counted |
| `max` | `--max-memory` larger than the machine: the system's wall must still win |
| `concurrent` | 8 and 16 programs growing at once; 8 with no reserve |
| `idle` | a program holding 6 GiB, idle, beside one growing with no reserve: it shows **whose** pages the kernel writes out, which is why the guard reads the system's swap and not the program's own |
| `doubling` | 8 programs doubling at the same moment: a limit the author accepted (MEMORY_LIMITS.md § 4) |
| `files` | a file of 1 TiB read whole (`p9`; `sparse.bin`, made with `truncate`, takes no disk) and a text that doubles, cut into lines each time (`p10`): one operation that builds millions of values. `p9` is harmless; `p10` grows to the edge of the machine |
| `admin` | not in `all`: it writes `/etc/zymbol/zymbol.toml`, so it needs `sudo` without a password, and it skips a machine that already has one. Under a reserve of 2 GiB set there, `p12` must read 2 GiB with the environment asking for 0 and with the user's file asking for 0, and 3 GiB with the environment asking for 3; under a `max` of 1 GiB, `p3` must stop at 1 GiB with `ZYMBOL_MEMORY_MAX=40GiB`; an unknown key must stop `zymbol` with status 2. The file is removed at the end, and on any exit |
| `cgroup` | `p9`, `p10`, `p11` (a file of 256 MiB written, read back and cut into lines), `p3` and `p8`, each in a cgroup of 1 GiB (`systemd-run --user --scope -p MemoryMax=1G -p MemorySwapMax=0`, through `WRAP` in `probe.sh`), both engines. Safe on any machine: the cgroup is the cap. It is the case where the kernel, and not the guard, meets the limit — `oom_kills` must stay 0 |

## What it found

On a Raspberry Pi (8 GiB, 2 GiB of zram) on 2026-12-15, and on a 15 GiB
workstation with 16 GiB of swap on disk on 2026-12-16. On both:

- **zram is not swap.** It is compressed RAM. Counting it let the Pi fall to
  31 MiB.
- **A cgroup is the program's own wall.** The reserve's floor used to leave
  nothing inside `MemoryMax=256M`.
- **The kernel keeps `MemAvailable` up by writing pages to disk.** With the
  swap not counted and the reserve at 0, a program took 6 GiB of swap, and the
  watchdog had to stop it.

The fix for the last one is to take out the swap the system pays (M-1).

The workstation after the fix:

| Group | Result |
|---|---|
| defaults, engines, deep, max, concurrent | every copy caught; the watchdog never fired |
| reserve0 | a caught `##Memory` or a clean stop (status 1), with 0.8–2.2 GiB pushed into the swap where before it was all of it |
| idle | the grower stopped; the kernel had written out the idle program's pages (4.8 GiB in one run) or the desktop's, never the grower's |
| doubling | all 8 caught, but together they took the system to 417–667 MiB available and 3.7–4.8 GiB of swap: each foresees only its own next step |

The kernel killed nothing, and neither machine was ever restarted.

The Pi again on 2026-12-16, with the binary of that fix (2ccbc63; `all`,
`PT=300`):

| Group | Result |
|---|---|
| defaults, deep, swap, max | every copy caught or ended, the zram untouched |
| concurrent | 8 and 16 at once, and 8 with no reserve: 32 of 32 caught |
| idle | the grower caught, nothing written to the zram |
| engines | the tree-walker's p3 and p5 caught; its p7 ran out of `PT` with 3.3 GiB still available — on a Pi the tree-walker needs `PT=900` (below) |
| reserve0 | p7 and p8 stopped by the watchdog at 35–41 MiB available; the tree-walker's p7 ran out of `PT`; with the swap counted, caught at 40 MiB. With the reserve at 0 there is no line, and the administrator asked for none |
| doubling | p5 caught, 8 of 8. **The eight copies of p2, under the defaults, were stopped by the watchdog: 33 MiB available, 272 MiB of zram left** |

Run again that night with `PT=900` (`engines`), the tree-walker caught all
three: p3 in 70 s, p5 in 91 s at 771 MiB available, and p7 in 479 s at block
436, foreseeing its next step of 32 MiB, with 799 MiB available at the
lowest. The watchdog never fired. The tree-walker's p7 with the reserve at 0
was not run again.

The watchdog fired five times, all in `reserve0` and `doubling`. The kernel
killed nothing, and the Pi was not restarted (its boot id did not change).

Eight programs doubling at once is a limit the author accepted
(MEMORY_LIMITS.md § 4). A ledger shared between programs kept them above the
reserve's line, and was ruled out: a file every program writes is a risk
opened, not a control. On a machine that runs many programs at once, the
control is a higher reserve in the configuration.

On 2026-12-17, on the workstation, the groups `files` and `cgroup` were added
for three failures found that day reading large files (GLB-156, -157, -158 in
`ZyDDT/HALLAZGOS/GLOBAL.md`). `cgroup`, with the binary before the fix and
with the binary after, `PT=300`:

| Probe | before | after |
|---|---|---|
| `p9`, both engines | stopped, status 1: the whole file asked for at once | caught |
| `p10`, VM | stopped, status 1, inside the cut | caught |
| `p10`, tree-walker | caught, by the doubling of the text before the cut | caught |
| `p11`, both engines | **killed by the kernel** (SIGKILL, no output) | caught |
| `p3`, `p8`, both engines | caught | caught |

`p11` is the third failure, the kernel's SIGKILL inside a cgroup. A text of
the same size built in memory (`p10`) did not reproduce it: the file the
program wrote is charged to the cgroup too, beside the program. Run by hand
with only the new margin added to the old code, it stopped cleanly (status 1)
four times of four; the `##Memory` that `!?` catches is the work of the second
fix. The watchdog never fired. `p10` uncapped was not run on the workstation;
it belongs on the Pi.

## On GitHub's runners, 2026-12-17 to 18

`interpreter/.github/workflows/stress.yml`, at the author's request: Linux
x86_64 and aarch64 (16 GiB, 3 GiB of swap on disk), each with the glibc binary
of the packages and the static musl one of the release, twice; macOS arm64
(`macos-15`, 7 GiB), one group a runner; Windows x86_64 (16 GiB). `all admin`,
plus `job` on Windows; `PT` 600 (300 on macOS).

| System | Result |
|---|---|
| Linux, all four | `admin` 6 of 6 everywhere. `cgroup`: p11 killed by the kernel in every sample, VM or tree-walker — **GLB-159**, the dirty page cache of a file just written counted as room; corrected that night (`2e8eea4`), after which the cgroup group was clean in 6 rounds of 6 and in the whole battery on all four. `swap`: with the swap counted, the RAM fell to 50–150 MiB and the watchdog fired on 12 probes of 16 — an open question for the author (`ROADMAP_V0012_ES.md` § E). `reserve0`, `doubling` and every `r0_` probe: KNOWN, as on the Pi |
| macOS | `files`, `deep`, `admin` and the program's own wall hold. The system's wall does not: p7 grew until `PT` with the swap up 21.8 GB, p5 and p8 were killed by the system, none of 32 concurrent copies was caught, and `doubling` lost the runner, as the whole battery on one runner had after 2 h 07 min. `kern.memorystatus_level` never fell under a third of the memory — **GLB-160**, open, for the author |
| Windows | 45 probes and checks: 0 failed, 1 KNOWN (`r0_swap_p7`), 2 slow (the tree-walker's p7 at `PT`). The Job Object of 1 GiB per process held all ten. `swap_p8` with the swap counted was caught at 5 MiB available |

Tracing GLB-159 (`trace.py`, `p11b`, `p11c`) took four rounds: traced
reading `memory.stat` every 20 ms, p11 was caught 28 times of 28; reading
`memory.current` alone, killed 10 of 10. The trace halves the program's pace,
enough for the file to reach the disk; a first fix built on the wrong reading
of that (`7c39d00`) did not hold, and is in the ficha.
