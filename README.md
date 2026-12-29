<p align="center">
  <img src="logo.png" alt="Zymbol-Lang" width="180"/>
</p>

<h1 align="center">ZyQuality</h1>

<p align="center">
  The Zymbol project's point of record for testing.<br/>
  One corpus, four engines, one verdict.
</p>

<p align="center">
  <img src="https://img.shields.io/badge/version-v0.3.0-informational?style=flat-square"/>
  <img src="https://img.shields.io/badge/language-Python-3776ab?style=flat-square"/>
  <img src="https://img.shields.io/badge/license-AGPL--3.0-blue?style=flat-square"/>
  <img src="https://img.shields.io/badge/corpus-661%20files-brightgreen?style=flat-square"/>
  <img src="https://img.shields.io/badge/goldens-659-brightgreen?style=flat-square"/>
  <img src="https://img.shields.io/badge/engines-3-brightgreen?style=flat-square"/>
  <a href="https://zymbol-lang.org"><img alt="web: zymbol-lang.org" src="https://img.shields.io/badge/web-zymbol--lang.org-7c3aed?style=flat-square"/></a>
</p>

---

## Why this exists

Zymbol had four engines when this was written. Ask them all the same question:

```zymbol
>> (10 ^ 20) ¶
```

| zytw | zyvm | zyjs | zyml † |
|---|---|---|---|
| `Runtime error: overflow` | `7766279631452241920` | `100000000000000000000` | `-1457092405402533888` |

Four engines, four answers, two of them plausible-looking numbers a program
would accept without complaint.

> † `zyml`, the OCaml engine, was **retired on 2026-08-17** — it could not run
> 131 of the 599 corpus files and diverged on 15 more, and the register VM beat
> it 3.4× on the largest real workload
> ([DEPRECATED.md](https://github.com/zymbol-lang/zyml/blob/main/DEPRECATED.md)).
> There were three engines after that, and since v0.0.11 there are four again:
> `zyjsvm`, the playground's default, is the Rust compiler and register VM ported to
> JavaScript, and builds the bytecode the Rust compiler builds. The table above stays because it is the argument
> this repository was built on, and because a fourth answer is exactly what made
> the disagreement undeniable — see `corpus/arity/` and `corpus/loops/labels/`,
> which exist because of that engine.

That was the first reason. The second is worse. Each engine had its own suite,
its own copy of the corpus and its own idea of which files it was allowed to
skip — so the corpus existed twice and had already drifted **28 files apart**,
and the missing ones were `arity/` and `loops/labels/`: the work v0.0.9 added
*because the four engines disagreed about labels*.

Everything now lives here, and every repository's test script is a wrapper over
`zyq`. The rules are in [GOVERNANCE.md](GOVERNANCE.md).

## Quick start

```bash
./zyq suite                          # the whole gate, one verdict
./zyq engines                        # what is installed, what is not
./zyq suites                         # the script suites and what each needs
./zyq consensus                      # the corpus through every engine
./zyq expect                         # the corpus against its .expected goldens
./zyq reject                         # forms every engine must refuse
./zyq audit                          # corpus hygiene
./zyq suite --only bench             # one script suite on its own
./zyq show corpus/path/to/case.zy    # what each engine said about one file
```

Python 3.8 or newer and its standard library — no build step, no package to
install, nothing to compile on a slow machine before it can test anything.

`zyq` was a compiled OCaml binary until 2026-12-15. The language was inherited
from [zyml](https://github.com/zymbol-lang/zyml), the OCaml engine; when zyml was
retired and OCaml was discontinued in the project (2026-10-11, `engines.toml`),
the runner was the last thing still asking for `ocaml-nox`, and on a Raspberry Pi
it was one more toolchain to install before a single test could run. It was
ported module for module (`zyqlib/` keeps the OCaml layout) and checked against
the binary before the binary was removed: identical output and exit status on
every subcommand, over the whole corpus, including `--json`, `--strict` and
`--regen`.

Its pattern language is still its own. `zyqlib/rx.py` parses the subset the
configs are written in and only then hands the result to Python's `re`, because
the two look alike and are not: `\d` is a literal `d` here, a class matches one
byte, and `a|ab` against `ab` does not match. The typed golden wildcards used to
be Python regexes in a shell script that silently degraded to a plain glob when
`python3` was missing; now `python3` missing means `zyq` does not start, which is
loud.

## What is in here

| | |
|---|---|
| `corpus/` | 793 `.zy` files, 787 with a `.expected` golden (2026-12-29) |
| `corpus.toml` | which engine may be judged on which file, and why not — 19 rules, each with its reason |
| `dropped.tsv` | what was retired from the corpus, when, and what holds its question now |
| `reject/` | 76 forms every engine must refuse — `@reject:` for a live bug, `@reject-pending:` for a rule decided and not yet built |
| `engines.toml` | how to run each engine |
| `suites.toml` | the script suites, so `zyq suite` runs them too |
| `fmt/` | formatter properties P1–P4, and its baseline |
| `tui/` | key input through a real pty — the one thing a pipe cannot test |
| `bench/` | benchmark programs and their gate — **not** tests, see below |
| `docs/` | verification of the annotated examples in `GUIDE.md` |
| `project/` | the registry and runner for the real programs written in Zymbol |
| `messages/` | the diagnostic inventory (`extract.py`: what exists) and its other half (`reach.py`: what any program provokes), each against a list baseline |
| `addressing/` | the bracket rule crossed with the whole action vocabulary |
| `cost/` | auto-free and complexity, asserted as ratios against their own control |
| `grammar/` | programs nobody wrote: do the four engines take the same ones, and answer the same |
| `lsp/` | the corpus through the language server, against `zymbol check` |
| `coverage/` | which code no test executes — a list to read, outside the gate on purpose |
| `stress/` | the memory guard (D-35) against a machine's last byte, uncapped beside a watchdog — never in the gate, refused without `ZYQ_STRESS=yes` |
| `platform/` | the native Windows runner — no bash, no coreutils, no WSL |
| `notes/` | historical measurement records |

### Not everything is differential

`zyq` answers *do the engines agree*. Many questions are not that shape and are
scripts, registered in `suites.toml` so `zyq suite` runs them anyway — `zyq
suites` lists them all and what each needs. Five of them, at length:

- **`fmt/`** — only one engine has a formatter, so there is nothing to compare;
  what is checked is that formatting preserves reparse, idempotence, semantics
  and comments across the whole corpus.
- **`tui/`** — `<<|` needs a real terminal. A program reading from a pipe never
  reaches raw mode, so `zyq`, which hands every engine a file descriptor,
  structurally cannot exercise it. `ptydrive.py` allocates a pty and feeds keys
  as the program asks for them. This had a README saying "the two outputs must
  be byte-identical" and nothing checking that they were.
- **`docs/`** — grades a document against the language rather than an engine
  against another, so it is reported and does not redden the gate.
- **`project/`** — a go engine, two TUI games, a neural-network library and a
  code auditor. Their suites cannot move here: each imports the application it
  tests. `apps.toml` says where they are, `run.sh` drives them through `zyq`,
  and their goldens sit beside them as Zofia's already did.

  Two questions per application, and both are the gate since 2026-10-02: do
  its goldens hold, and do `zytw` and `zyvm` agree on it.

  This is the strongest regression signal the project has, and it was the
  weakest link: each application had a runner of its own that decided
  correctness by `grep -q FAIL` over the suite's output, so a suite that
  crashed half way through printed no `FAIL` and passed. Comparing against
  goldens instead found two of Zofia's programs erroring where their goldens
  record numbers, and running GO's suites on more than the tree-walker — which
  nothing had ever done — found two that zyml gets wrong.
- **`web/`** — the web repository's own suites, the ones that need `node` and
  nothing else: the example pool through the CLI and the browser engine, the
  Markdown twins, the licences, the published skill, the playground's
  translations and symbol cards, the stand-ins the browser has for a shell.
  They ask what `zyq consensus` cannot, and until 2026-10-10 nothing in the
  gate asked it: `test_shell.mjs` was red for days while `zyq suite` was green,
  because the browser refused the command the published games seed their
  generator with (ZYJS-059). `run.sh` classifies every `tests/test_*.mjs` of
  that checkout — run, or left out with its reason — and a test file in neither
  list fails it, so a new one cannot stay outside by not being mentioned. The
  two that drive a real browser are left out by name.

### `bench/` is not part of the corpus

A benchmark prints elapsed wall time, so no two engines can ever agree on its
output. Keeping one in the corpus means carrying an exclusion rule to silence
it, a golden nobody can check, and a number in every report that has to be
explained away.

The twelve programs in `bench/` were in three places at once: seven benchmarks
and a stress test in `interpreter/tests/scripts/`, four more as `stress_v2/`
inside the corpus, and `lib_time.zy` — the timing module they all import — in
both. Of the four suites in the project, none of the interpreter's ran them
(they all excluded `*/scripts/*`) and zyml's skipped them by `grep -L lib_time`.
The only runner that executed them was the browser parity suite, where all ten
failed — and those ten failures were reported as divergences of the JavaScript
engine.

`interpreter/tests/scripts/run_all.sh` and `bench_gate.sh` still live with the
binary they measure and read the programs from here.

## How it decides

**Equivalence classes, not pairwise comparison.** With four engines, pairwise
gives six comparisons and no story. Grouping by answer gives it directly: one
class means agreement, and the shape of the classes names the outlier.

```
DIVERGE arith/pow_overflow.zy
    zytw                   ERROR stderr: Runtime error: power operation overflow
    zyvm                   7766279631452241920
    zyml                   -1457092405402533888
    zyjs                   100000000000000000000
```

**An answer is stdout *and* a verdict.** Comparing stdout alone cannot tell
"printed nothing and ran" from "printed nothing and refused to compile" — which
is the exact shape of the `@:label!` bug, where a label that was never declared
made one engine reject, one ignore and two do a third thing, all printing the
same empty stdout. Every pairwise suite passed it. Not the error *text*: engines
word diagnostics differently and always will (`--strict` asks for that too).

**Only engines that ran get a vote.** Missing, timed out and refusing the
program are three different things, and none of them is a wrong answer. An
engine that is not installed is reported and never counted as a pass.

**Each engine runs in a scratch directory of its own.** The `std/io` and
`std/db` tests write files; without isolation the engines race over the same
paths and the loser reports a divergence that says nothing about the language.
This was not hypothetical — it produced a false positive on the first run.

**Where the corpus sits is never part of the answer.** 47 goldens carried the
path the corpus had when they were recorded, so they passed in exactly one
checkout, on one machine, run from one directory. The corpus root is stripped
from every diagnostic before comparing.

**Three comparison modes.** `exact` is the default, because for text and
collections "close" means nothing. `numeric` compares numbers with a tolerance;
the default is **1 ULP** rather than a fixed epsilon, which is far too permissive
near zero and far too strict at 1e18. Integers are always exact — two engines
disagreeing on an integer have a bug, not a rounding difference.

## The corpus knows about itself

Every runner used to carry its own idea of which files it could not compare: a
`@vm-skip` marker, a `VM_COMPARE_EXCLUDE` regex, a 40-entry `SKIP_SET` literal
inside JavaScript, a `grep -L lib_time`, and nothing at all. None could read the
others, so a file excluded from the browser comparison because it shells out was
still counted as a divergence by zyml.

`corpus.toml` is that, once:

```toml
[[rule]]
match = "i18n/test_bash*.zy"
engines = ["zyjs"]
tag = "BASH_EXEC"
reason = "`<\\ shell \\>` has no browser equivalent"
```

The reason is **required**. An exclusion nobody wrote a reason for is
indistinguishable from a bug somebody hid. Tags let a gate drop a whole class —
`--without STD_DB` is what the release workflow used `VM_COMPARE_EXCLUDE` for.
The same file also holds the redactions (output the *network or the clock*
decided, which no engine can be right about) and the golden wildcard table.

A file in another repository declares its own rule instead, so it travels with
the file:

```zymbol
// @zyq-skip zyjs: the browser has no ODBC
```

## Adding an engine

An entry in `engines.toml`, never a patch to the runner:

```toml
[[engine]]
id = "zyrs"
cmd = ["${ZYRS_BIN:-path/to/engine}", "run", "{file}"]
check_cmd = ["path/to/engine", "check", "{file}"]   # optional
lang = "zymbol"
unsupported = ["Parse error:"]   # stderr prefixes meaning "cannot run this"
desc = "..."
```

## Current state

Measured 2026-10-25 on `interpreter` `11d121d`, the whole gate (`./zyq suite`): **all gates pass**.

| | |
|---|---|
| consensus, three engines | 714 files: **708 agree, 0 diverge**, 6 excused for every engine |
| goldens | 677 via `run` and 31 via `check`, all match, **none unchecked** |
| rejections | 57 forms, all refused by all three engines |
| `--strict` | compares what the engines SAY, normalised as ZyDDT normalises it (no colour, no excerpt, the line of a location): the files where the words differ are inventory, not a gate |
| messages | 453 one-sided entries (419 Rust only, 34 `zyjs` only), 177 on the shared surface, nothing new on it |
| reach | 169 diagnostics nothing provokes, each listed in the baseline |
| project | 9 applications: every golden holds, and `zytw`/`zyvm` agree on every one |
| ZyDDT | GREEN: 46 axes, 1 765 cells (all agree, none KNOWN), 12 pins, no finding open |
| cost | 25 cases, every ratio within its limit, none KNOWN |

Three things the gate could not see until 2026-10-02, because the verdict was
green over them: eight exclusions whose reason was the colour of the CLI's
output, which hid four real divergences and five corpus files that had not run
in any engine since the import; a diagnostic inventory whose baseline was half
dead entries; and `reach`, outside the gate on a reason that was no longer true,
red under an `all gates pass`.

### History

**2026-08-17, v0.0.9, 599 files, three engines.**

**Consensus** — `./zyq consensus`:

| engines | agree | diverge |
|---|---|---|
| `zytw, zyvm` | **597** | 0 |
| all three (`+ zyjs`) | **597** | 0 |

Two files are excused for every engine: a module with no output of its own, and
`manual_check.zy`, an interactive tool that shells out and waits for a person.
The browser engine declines 40 more by declared rule — no terminal, no
filesystem, no shell — reported as *unsupported* rather than as a wrong answer.

**Read the zero for what it is.** It is not the same zero as a fixed bug. On
2026-08-16 the four-engine sweep was 582 agree / 15 diverge, and **all 15 were
zyml**, which was retired the next day. Removing an engine removes its
divergences by removing the engine. What makes this zero worth stating is where
those 15 sat: on almost all of them the Rust engines were the *stricter* side and
zyml the permissive one — it ran `scope_underscore_inner_error.zy` and printed
`42` where both Rust engines refuse the access — so retiring it did not bury a
tree-walker or VM bug behind a smaller number.

It did not bury the ones that go the other way either, because those were never
here: `Divergente_ES/` in the main workspace holds the probes where zyml was
*right* and a Rust engine wrong — DM-01, integer overflow going unchecked in the
tree-walker when the operand is a variable rather than a literal, is still open
and still the tree-walker's bug. A retired engine's findings outlive it only if
they were written down somewhere it does not own.

Before that, the historical figure: on 585 files with all four engines it was
480 agree / 103 diverge — 90 the browser engine alone, 12 zyml alone, 1 both,
and none where the tree-walker or the VM was the outlier. The browser engine's
90 are now declared rules rather than divergences.

**Goldens** — `./zyq expect`: **576 of 576 match via `run`, 21 of 21 via
`check`, nothing unchecked.** That last part matters. Five goldens used to sit in
the corpus with no engine able to produce them — four benchmarks and one file
held out by a stale skip marker. `zyq audit` reported them rather than letting
them read as passes; moving the benchmarks to `bench/` and deleting the stale
marker removed the category instead of the symptom.

**Rejections** — `./zyq reject`: **6 of 9 forms refused everywhere, 3 accepted
somewhere.** Every one of the three is the browser engine: it runs
`m[1][2] = 77` and `x[k]$~ v` as a statement, changes nothing and exits 0, where
the CLI rejects the first with five errors. A silent no-op is worse than a
program that does not compile, and no consensus suite can see it, because
consensus compares what programs print and a refused program prints nothing.

## Grading the grader

`./zyq selftest` runs 56 checks (2026-10-02) over the pattern matcher, the
globs, the golden line matcher, the skip-marker parser, the output filters and
the diagnostic normalisation, against cases whose answer is known by reading
them — one of them on stderr captured from two engines. It is the first step of
`zyq suite`.

The two harness defects found while producing the first consensus numbers — an
argv list reversed by a double `List.rev`, and a missing module resolver that
made every `<#` import fail — both inflated the divergence count, and neither
was visible in the output. A bench that grades the whole corpus has to be graded too.

## Roadmap

- **Phase 1 — consensus** ✅
- **Phase 2 — goldens, rejections, hygiene, one verdict** ✅
- **Phase 3 — oracles: moved to ZyDDT.** A ZyDDT cell may carry `oracle.py` /
  `oracle.js`, the same computation in another language, and 130 do. `cases/`,
  the eight curated cases seeded here on 2026-08-07 for this phase, was never
  run by anything; it was retired on 2026-10-02 (`dropped.tsv`), and two of its
  eight still diverged — `"hello"$?? ""` and `"hello" $/ ""`, now GLB-078 and
  GLB-079. The `zyq oracle` and `zyq bench` stubs, which exited 3, went with it.
- **Phase 4 — benchmarks** — `bench/` is a suite (`zyq suite --only bench`),
  gated against a per-machine baseline; `cost/` asserts what a baseline cannot,
  ratios against a control. Running Zymbol against Python and JavaScript on the
  same algorithm is not built.

## Licence

AGPL-3.0-only, matching the rest of the project.
