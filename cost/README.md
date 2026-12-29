# `cost/` — what a program may cost, as a ratio

Two questions nothing else in this repository can ask.

**Does auto-free still work?** It is required to be *invisible* — a correct
program prints the same thing with and without it — so its effect exists only in
the high-water mark of memory. The way to see it is a pair of programs that do
**identical work** and differ only in the **lifetimes** of their values:

| | | `zytw` | `zyvm` |
|---|---|---:|---:|
| two aggregates, used one after the other | subject | 236 MB | 38 MB |
| the same two, both alive at the last statement | control | 465 MB | 70 MB |
| | ratio | **0.51** | **0.55** |

With auto-free off, the subject *is* the control and the ratio is 1.00. The
declared limit is 0.70.

**Did something change complexity?** `bench/` runs each program at one size, so
a change from linear to quadratic reads as "slower" until the input grows and it
reads as a hang. Here the same program is run at `N` and at `N × 4`: linear is
4.0, quadratic is 16.0, and the limit sits between them.

**What does a function call cost?** The same Life generation written twice — a
neighbour count called once per cell, and the same count inline — run at one
size (`time-ratio`). Measured 2026-09-30: 1.14 under the VM, 0.87 under the
tree-walker. The limit, 1.30, guards the call path; it does not claim the 14 %
is understood — see the case's comment in `cost.toml` for what was measured and
what was not.

**Does a call cost what the function needs, or what it is long?** The same
function with one statement and with 64 in a branch that is never taken, so both
programs execute the same instructions (`time-ratio`). It is 1.0 where a frame
holds what is alive at once. Under the VM it was 2.76 until 2026-10-10, when its
frame held a register for every temporary the body ever asked for (`ZYVM-010`).

## Why ratios and not a baseline

`bench/baseline.txt` records milliseconds and says so in its own header —
*"machine-specific … host=zymbol"*. That is the right instrument for *did this
get slower*, and the wrong one for *does this mechanism still work*: the numbers
must be re-recorded on every machine, and re-recording is precisely the move
that makes a regression disappear.

Every case here carries its own control, measured in the same run, on the same
machine, seconds apart. A ratio survives a faster laptop, needs no baseline, and
cannot be quietly re-recorded: to move it you edit `cost.toml`, where the number
is read as what it is.

## Running it

```bash
./run.py                 # exit 0 green, 1 red, 2 no verdict
ZYMBOL_BIN=/usr/bin/zymbol ./run.py
```

## Reading the report

| tag | meaning |
|---|---|
| `PASS` | the ratio is within its declared limit |
| `FAIL` | it is not, and nobody wrote down why — a regression |
| `KNOWN` | it is not, and the case names an open finding: declared debt, printed in full every run, not counted against the gate |
| `SKIPPED` | a timed ratio whose base run fell below `min_base_ms`, for an engine that is also *counted* (`zytw`, `zyvm`): the counted ratios printed under it are exact and have no floor, so they answer the case — and the line says so, and says it too when they fail, because then they are the verdict |
| `NO VERDICT` | it could not be measured — a base run below `min_base_ms` on an engine nothing counts for (`zyjs`, a `count_off` case, a `time-ratio`), or counted ratios that could not be taken |

`KNOWN` is keyed by engine, because a finding belongs to an engine. And when a
`KNOWN` case starts passing the runner says so and asks for the finding to be
closed — an `open_finding` nobody removes is how debt becomes permanent.

## A copy the clock cannot see

`clock_off = "<reason>"` asks a growth case by the counters alone. It is for a
copy that a scan hides: `s$[a..b]` stopped copying the whole text on 2026-10-16,
and each slice still counts the text's characters, so the clock stays quadratic
while `bytes` goes linear. The reason is printed on every run, and a
`clock_off` case that nothing counts is `NO VERDICT`.

## Sizes are per engine

One question, asked at the size each engine can answer it at (`n_by_engine`).
The Rust engines need hundreds of thousands of elements before a run is longer
than starting a process; the browser engine needs minutes at that size. Splitting
a case in two would make it two questions, and the day one was fixed nobody
would notice the other still asking the same thing.

**The faster the engine, the larger its case has to be** for its own ratio to
mean anything. `min_base_ms` is what refuses the measurement instead of
reporting a pass nobody should trust.

**What answers under the floor.** Sizes are calibrated on one machine, and a
CI runner two times faster than it puts the base runs of six cases under 40 ms
(GLB-128) — not because anything regressed. For `zytw` and `zyvm` the same case
is *also* asked in `--count` units, which are exact and have no floor, so a
timed ratio the floor refuses is reported `SKIPPED` and the counted ratios are
the verdict. Nothing is lowered: the floor is the same, and where nothing counts
— `zyjs`, a case with `count_off`, a `time-ratio` — the clock is the only
instrument there is, and an unreachable floor is still `NO VERDICT`. The `GREEN`
line says how many readings were set aside this way.

## `sweep.py` — the cases nobody thought of

`cost.toml` holds a case for each defect somebody met. `s = s x` had one and
`s = s$++ x`, the same append, did not, and copied the text for ten weeks. So
`sweep.py` writes the product instead: each way to grow, edit and read a value ×
each place it can live × each engine, and asks whether four times the size is
four times the work.

`--counted` is the suite `complexity` of the gate: twenty seconds, only the two
engines that count, exact on any machine. Without it the clock is asked too, in
the four engines: it also sees a scan, and takes some minutes on a quiet machine.
`KNOWN` says which cells stay quadratic and why; most are the value model, and
Python pays the same. A new operator, or a new place for a value, is a line there.

The clock proves itself first: if a loop inside a loop does not read as quadratic,
the answer is `NO VERDICT`. The first version said that the browser's engines had
nothing, and it was measuring how Node starts.

## `mix.py` — nor the ones between two of them

`sweep.py` is a list too. It had `x[1>i]$~ v` with a list inside `x`, and with a text it copied the text. So here only the
parts are written: the operations (`ATOMS`), where in a value the collection lives (`HOMES`) and where in a program
(`PLACES`). What is right needs no table: an operation alone does work that grows with the turns, and so do any two.

    ./cost/mix.py               the suite `mixes`: 47,000 cells, a minute and a half, exact counts
    ./cost/mix.py --walks       the suite `walks`: processor instructions, 1,000 elements against 64,000 (valgrind)
    ./cost/mix.py --all         every home in every place: 110,000 cells, some minutes
    ./cost/mix.py --random 3000 sequences of 3 to 5; it prints its seed
    ./cost/mix.py --answers     the four engines have to say the same
    ./cost/mix.py --clock       zyjs and zyjsvm, which count nothing: each operation alone, timed

**A new operator is a line in `ATOMS`**, and nothing else: its pairs with all the others are asked without writing them.
`HEAVY` is what costs the whole collection by nature, with the reason. An operation that nobody wrote there is not asked.

## What is open

`ZYJS-087`, since 2026-12-29, in `zyjs` only: removing a key of a dictionary moves the ones after it. `GLB-183` was the
same in the Rust engines, declared and fixed that day.

Before it, `ZYVM-022` (`autofree/call-result`, 1.8 under the VM: what a call returned and the caller used once
stayed in its temporary register), declared on 2026-10-12 and fixed on 2026-10-19. And before that,
nothing since 2026-10-10: `ZYTW-010` (`growth/module-call-that-writes-one-cell`, 13.8 under the tree-walker)
and `ZYVM-010` (`call/frame-as-large-as-every-temporary`, 2.76 under the VM) were declared here as `KNOWN` and
fixed that day; both cases are plain `PASS` now, and a ratio that climbs back is a regression.
`ZYVM-023` (`growth/concat-*`, `s = s "x"` copying the whole text on every append) was the first debt declared
on a **counted** ratio, `bytes`, on 2026-10-16, and was fixed the same day. Until then the runner read
`open_finding` only on the clock's ratios; it reads it on the counted ones too, and calls a debt paid only
when every reading of its engine passes — a defect `--count` is blind to passes every counted ratio while
it is still open.
