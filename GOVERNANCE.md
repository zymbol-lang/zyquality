# The point of record

Zymbol has four engines in two repositories: the tree-walker and the register VM
in `interpreter/`, and their two JavaScript counterparts in `web/` — `zymbol.js`
(`zyjs`, a tree-walker) and `zymbol_vm.js` (`zyjsvm`, the Rust compiler and VM
ported, the playground's default since v0.0.11). **They are graded here, against
one corpus, under one set of rules.** This document says what that commits each
repository to.

> There were four until 2026-08-17, when `zyml` — the OCaml closure-compiling
> engine — was retired. It could not run 131 of the 599 corpus files and
> diverged on 15 more, while the two Rust engines diverge on zero, and its speed
> case did not survive real load (3.4× slower than the register VM at 19×19 go,
> after copy-on-write). Its repository is archived and `zyml/DEPRECATED.md` has
> the numbers. **This document keeps its history**: `corpus/arity/` and
> `corpus/loops/labels/` exist because of it, and a rule whose reason has been
> deleted is indistinguishable from one nobody can justify.

## The rule

> A change to any engine is validated against ZyQuality. A suite that grades an
> engine against files it owns itself is not a gate — it is that engine's
> opinion of itself.

Concretely:

| repository | its gate | what it runs |
|---|---|---|
| `interpreter` | `bash tests/scripts/vm_compare.sh` | `zyq consensus --engines zytw,zyvm` |
| `web` | `node tests/test_runner.mjs` | `zyq consensus --engines zytw,zyjs` |
| the project | `zyq suite` | all of it, one verdict |

`zyq suite` is the whole thing: selftest, corpus hygiene, rejections, goldens,
consensus, and then the script suites registered in `suites.toml` — twelve on
2026-10-02, from the formatter audit and the pty harness to ZyDDT and the cost
gate.
`zyq suites` lists them and says what each needs; `zyq suite --only bench` runs
one, which is what a CI runner that owns the benchmark baseline wants.

Each repository's own script keeps its name, its flags and its exit codes. They
are wrappers. They exit **2** when ZyQuality is absent — never 0, because a gate
must not read "nothing ran" as "nothing failed".

## Why one corpus and not four

The corpus used to exist twice, in `interpreter/tests/` and here, and the copies
had drifted 28 files apart. The missing ones were `arity/` and `loops/labels/` —
the files v0.0.9 added *because the four engines disagreed about labels*. They
were tested by one runner and invisible to the other three.

Underneath that, each runner carried its own idea of which files it could not
compare: a `@vm-skip` marker, a 40-entry `SKIP_SET` literal inside JavaScript, a
`grep -L lib_time`, and nothing at all. None could read the others. A file
excluded from the browser comparison because it shells out was still counted as
a divergence by zyml.

Three concrete things were invisible until the four engines were put in one
place, and all three were found on the first sweep:

- **The browser engine accepts `m[1][2] = 77`.** It runs the line, changes
  nothing, exits 0. The CLI rejects it with five errors. A silent no-op is worse
  than a program that does not compile, and no suite could see it, because
  consensus compares what programs *print* and a refused program prints nothing.
  That is what `reject/` is for.
- **47 goldens carried the path the corpus had when they were recorded** —
  `tests/arity/x.zy:8:1`, or an absolute `/home/…`. They passed in exactly one
  checkout, on one machine, run from one directory. `zyq` strips the corpus root
  before comparing, so a golden now says the same thing everywhere.
- **The typed golden wildcards silently degraded.** `***int***` was a Python
  regex, and without `python3` the runner fell back to a plain glob — turning
  "an integer goes here" into "anything at all goes here", on the machine least
  likely to be checked. `zyq` has no fallback because it has no dependency.

## The whole map

Everything that answers a question about the language is here. Nothing that
does is anywhere else.

```text
zyquality/
    zyq                 the differential runner (Python 3, standard library only; code in zyqlib/)
    corpus/             714 .zy, 708 with a .expected golden (2026-10-25)
    corpus.toml         who may be judged on what, and why not
    dropped.tsv         what left the corpus, when, and what asks its question now
    reject/             forms every engine must refuse
    suites.toml         the script suites, so `zyq suite` runs them too
    fmt/                formatter properties P1-P4 + its baseline
    tui/                key input through a real pty + its cases
    bench/              benchmark programs, their runners and baseline
    cost/               auto-free and complexity, as ratios against a control
    messages/           the diagnostic inventory, and which of it is provoked
    addressing/         the bracket rule crossed with every action
    lsp/                the language server against `zymbol check`
    coverage/           what no test executes (outside the gate, on purpose)
    stress/             the memory guard against the machine's last byte (never in the gate)
    docs/               GUIDE.md example verification
    project/            the real programs written in Zymbol
        apps.toml       where each application's suites live
        run.sh          drives them through zyq: goldens and engines, both gated
    platform/           the native Windows runner (no bash, no WSL)
    notes/              historical measurement records
```

| was | is |
|---|---|
| `interpreter/tests/**/*.zy` + `.expected` | `corpus/` |
| `interpreter/tests/scripts/vm_compare.sh` | `zyq consensus --engines zytw,zyvm` |
| `interpreter/tests/scripts/engine_compare.sh` | `zyq consensus` |
| `interpreter/tests/scripts/expected_compare.sh` | `zyq expect` |
| `interpreter/tests/scripts/semantic_compare.sh` | `zyq expect --via check` |
| `interpreter/tests/scripts/fmt_property.sh` | `fmt/fmt_property.sh` |
| `interpreter/tests/scripts/fmt_idempotency.sh` | `fmt/fmt_idempotency.sh` |
| `interpreter/tests/scripts/bench_*.zy`, `stress.zy`, `lib_time.zy` | `bench/` |
| `interpreter/tests/scripts/run_all.sh`, `bench_gate.sh` | `bench/` |
| `interpreter/tests/scripts/guide_verify.py` | `docs/` |
| `interpreter/tests/scripts/run-project-tests.sh` | `project/` |
| `interpreter/tests/scripts/run-tests.ps1` | `platform/` |
| `interpreter/tests/scripts/*.md` | `notes/` |
| `zyml/tests/cases/*.zy` | `corpus/smoke/` (kept: 22 files that outlived the engine) |
| `zyml/tests/ptydrive.py`, `tests/tui/` | `tui/` (kept: the pty driver is engine-agnostic) |
| `zyml/tests/parity.sh` | retired with the engine, 2026-08-17 |
| `GO/試験/全試験.sh`, `serpiente/pruebas/todas.sh`, `klingon_galaxy/mIw/Hoch.sh` | `project/run.sh` (the suites stay; the verdict moved) |
| `zyml/tests/rejects.sh` | `zyq reject` |
| `web/tests/test_runner.mjs` | `zyq consensus --engines zytw,zyjs` |

What stayed, and why:

- **`web/tests/run_one.mjs`** — the driver for the JavaScript engine. It belongs
  with the engine it drives; `engines.toml` points at it. ZyQuality had a copy
  that skipped the static-check pass, and deleting that copy fixed 14 files.
- **`web/tests/test_*.mjs`** (licences, Markdown twins, catalog, DOM, symbols,
  i18n, `.zyp`, limits) — they grade a website, not the language.
- **`interpreter`'s `#[test]` functions** — they live inside the crates and
  test units rather than behaviour. `cargo test` is unaffected.
- **`interpreter/examples/`** — that repository's own example programs.
  `fmt/fmt_property.sh` sweeps them when the checkout is there.
- **The application test suites** — `GO/試験/`, `serpiente/pruebas/`,
  `klingon_galaxy/mIw/`, `Zofia/tests/`, `ZyAudit/测试/`. A suite imports the
  application it tests (`<# ../核/盤 => 盤`); move the file and the import points
  at nothing. Their goldens sit beside them, which is what Zofia already did and
  the only arrangement where `zyq expect` finds a pair. What moved here is the
  registry, the runner, and the verdict — `project/apps.toml` and
  `project/run.sh`, gated by `zyq suite`.

Every other repository keeps a script with the old name that delegates here.

## What lives here and what does not

**Here.** Anything that answers *does the language behave correctly, and do the
engines agree*: the `.zy` corpus, the `.expected` goldens, the rejection corpus,
the exclusion rules, the redactions, the wildcard table, and the runner. The
benchmark programs are here too, in `bench/` — but outside the corpus, because a
program that prints elapsed wall time can never be compared, and a file the
corpus can never compare does not belong in it.

**Not here.** Tests of a *product* rather than of the language. `web/` keeps its
own suites for licences, Markdown twins, the example catalog, the DOM and the
playground's translations: those grade a website. `interpreter/` keeps its
Rust unit tests, which live inside the crates and test units, not behaviour, and
`fmt_property.sh`, which exercises a feature only one engine has. All of them
read the shared corpus where they need `.zy` files.

## Adding things

**A test.** Drop the `.zy` in `corpus/` — unless it prints elapsed time, in
which case it is a benchmark and belongs in `bench/`. Then record its golden and
read the diff:

```bash
./zyq expect --regen --new --engines zytw --filter your/new/file
git diff corpus/
```

**A case has to make observable what it measures.** This is the one rule that
cost the most to learn. `corpus/arithmetic/03_logical_ops.zy` checked the whole
truth table of `&&` and `||`, passed in every engine for as long as it existed,
and all the while the tree-walker was evaluating both sides of both operators: a
truth table cannot tell short-circuiting from evaluating everything, because the
answer is the same either way. Only a right-hand side with an *effect* separates
them, which is what `06_short_circuit.zy` does and why it caught `DM-19`.

So when a case is about how something is evaluated — order, laziness, aliasing,
copying — the thing being measured has to reach stdout. A case that records the
final answer measures the answer; a case that prints from the operand measures
the behaviour. When a bug survives a case that looked like it covered it, the
case was not written badly: it was measuring the result instead of the conduct.

**An exclusion.** A `[[rule]]` in `corpus.toml`, with a reason. The reason is
required: an exclusion nobody wrote a reason for is indistinguishable from a bug
somebody hid. If the file lives in another repository, put a `// @zyq-skip:`
marker in the file instead, so the rule travels with it.

**And an exclusion has to keep being true.** `zyq consensus --audit-exclusions`
starts the excused engines anyway and reports every rule whose engine now
answers what everybody else answers. It runs inside `zyq suite`, so a rule that
expires turns the gate red rather than waiting for somebody to reread it: about
three seconds over 661 files, because only the excused engines are started and
only on the files that excuse them.

`audit` cannot ask this. `audit` is static — it finds a rule matching no file —
and whether a rule is still *true* needs the engines started. Same split that
puts `@reject-pending` in `reject` rather than in `audit`.

The bar for calling a rule expired is deliberately the strong one: same answer
**and the same words**, whatever `--strict` the run asked for. The ordinary
comparison reads stdout and the verdict category, so two engines that refuse a
program for unrelated reasons look identical — `stdlib_db_type_err.zy` is
`db: expected String name` on the CLI and `std/db is not available in the web
playground` in the browser, and both are an empty stdout and a runtime error.
Under the loose reading the tool tells you to delete a rule about an engine that
still has no ODBC. Measured 2026-08-30: the loose bar reported 12 expired rules
in the corpus and the strong bar reported **none**. All twelve were wrong.

It also asks about a file **no engine is left to judge**. With two engines and
one excused there is no verdict at all, so requiring agreement first would make
the check blind exactly where the oldest markers come from — `@vm-skip` was born
in `vm_compare.sh`, a two-engine runner. That is the case that found six dead
markers in `Zofia/tests/`: the VM had caught up, nobody retired the marker, and
six files had quietly stopped being compared at all.

One inconsistency stands, named rather than tidied away: an in-file marker
(`@vm-skip`, `@skip-parity`) carries **no reason**, while a `corpus.toml` rule
requires one. So the report prints an empty reason for those, which is honest —
there is nothing to print.

**Same words means the same words, not the same colour.** Until 2026-10-02 the
strong bar compared stderr byte for byte, and the CLI writes ANSI colour into a
pipe and draws the source line under each diagnostic while the browser engine
does neither: no exclusion of a refused program could ever expire, whatever the
engines said. Eight ANSI_FORMAT rules lived on that: three were stale the moment
stderr was normalised (`Compare.normalise_diagnostics`, the rules of ZyDDT's
`[normalise]`), and five excused corpus files that had not run in any engine
since the import. A reason that is about presentation is not a reason an engine
cannot be judged.

**A reason has to be true, not only present.** The audit asks whether an
exclusion is still NEEDED — whether the excused engine now agrees. It cannot ask
whether what the reason says is so. Six files were excused from the browser
because "`<\ shell \>` has no browser equivalent", and none of them ever reached
a shell: they did not parse in the CLI. That is read, not computed.

**An engine.** A `[[engine]]` entry in `engines.toml`, never a patch to the
runner. If it cannot run something, declare the stderr prefixes it uses to say
so — a missing feature must be reported apart from a wrong answer.

**A rejection.** A `.zy` under `reject/` whose first lines say `// @reject: why`.
Earn its place: it has to be a form the language deliberately refuses, not
merely one that happens to fail today. `zyq audit` fails a file under `reject/`
that carries no reason at all — the same argument `corpus.toml` makes about an
exclusion nobody justified.

There are **two markers**, because there are two reasons a rejection can be red
and they are not the same news:

| Marker | Means | Effect on the gate |
| --- | --- | --- |
| `// @reject:` | The language refuses this **today**. Some engine implements the rule | An engine that runs it is a live bug: red, exit 1 |
| `// @reject-pending:` | The rule is **decided and not built**. No engine refuses it yet | Reported apart, does not fail the gate |

The test that survives contact with the files is *is the rule built anywhere?* If
some engines refuse the form and one runs it, the rule exists and that engine has
a defect — `@reject:`. If **no** engine refuses it, nothing has regressed, and
the entry is a decision waiting for an implementation — `@reject-pending:`.

The distinction exists because a red that cannot tell a regression from a backlog
item is a red that gets learned and ignored, and this suite was carrying one of
each with no way to see which was which.

`@reject-pending:` expires. A pending form that every engine now refuses is
*built*, and `zyq reject` fails with `PROMOTE` until the marker is changed to
`@reject:` — otherwise the backlog entry outlives the work. That check needs
engine results, so it lives in `reject`; the missing-reason check is static and
lives in `audit`.

A third case exists and deliberately has no marker: a rejection that a pending
*decision* will **retire** rather than promote — `assignment/03` and `04` state
today's `$~`-as-a-statement rule, which decision 12 reverses. Those stay
`@reject:`, because the rule is real until it is not, and each says so in its own
reason. Inventing a marker for it would be encoding a schedule in the gate.

## What a red gate means

**A red is a regression.** Measured 2026-10-02, `zyq suite` is green — all
gates pass — and every red it can produce means something changed: a golden, a
rejection, an agreement, a baseline that rose, a dead entry left in a baseline,
or a declared debt that was paid and not closed. Declared debt is not red:
`cost/` and ZyDDT report a filed, open finding as KNOWN on every run, by its id,
and turn red the day it passes.

The other way round is the one to watch. A gate is only as green as the
questions it asks, and three things sat under a green verdict until that day
(the README's *Current state* has them): exclusions whose reason was the colour
of the output, a baseline half made of dead entries, and a suite outside the
gate — red — on a reason that had stopped being true. `zyq suite` printed *all
gates pass* over all three.

The record of 2026-08-18, when the gate was red with three rejections the
browser engine accepted and two stale goldens of Zofia, is in the history of
this file.

## Grading the grader

`zyq selftest` runs 56 checks (2026-10-02) over the pattern matcher, the globs,
the golden line matcher, the skip-marker parser, the output filters and the
diagnostic normalisation — against cases whose answer is known by reading them.
It is the first step of `zyq suite`.

This is not ceremony. The two harness defects found while producing the first
consensus numbers — an argv list reversed by a double `List.rev`, and a missing
module resolver that made every `<#` import fail — both inflated the divergence
count, and neither was visible in the output. A bench that grades the whole
corpus has to be graded itself.

Two more came from this exercise. The in-file skip marker was read from the
first ten lines, and the first file to carry one had a fourteen-line header
explaining why — so it sat past the window and did nothing. And the legacy
markers `@vm-skip` and `@skip-parity` were read as "excuse every engine", when
each had lived in a two-engine runner where that reading is indistinguishable
from "excuse this one"; widening them removed a file from the four-engine
comparison that all four engines in fact agree on.
