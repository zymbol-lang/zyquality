"""Consensus: run one program through every Zymbol engine and ask whether they
agree.

The model is equivalence classes rather than pairwise comparison.  With four
engines, pairwise gives six comparisons and no clear story; grouping by output
gives the answer directly — one class means agreement, and the shape of the
classes says who is the odd one out.

`10 ^ 20` produces four classes of one engine each, which is exactly the result
that motivated this tool.
"""

import os

from . import compare as Compare
from . import corpus as Corpus
from . import engine as Engine
from .text import remove_extension


class Vote:
    """What an engine's answer consists of.

    Originally this was stdout alone, which cannot tell "printed nothing and
    ran" apart from "printed nothing and refused to compile".  That is not a
    corner case: it is the exact shape of the `@:label!` bug — a label that was
    never declared, which one engine rejected, one ignored and two treated as a
    third thing, all of them printing the same empty stdout.  Every pairwise
    suite passed it.

    So a vote is stdout *and* a verdict.  Not the error text: engines word
    diagnostics differently and always will, and requiring that to match would
    report a divergence on every rejected program in the corpus.  `--strict`
    asks for it anyway, for the day that becomes the work."""
    __slots__ = ("out", "verdict", "err")

    def __init__(self, out, verdict, err):
        self.out, self.verdict, self.err = out, verdict, err


# A verdict is ("agree", vote), ("split", [(vote, [ids])]) largest class first,
# or ("toofew",) when fewer than two engines could run it.
# A reason an engine sat out is ("status", status) or ("excused", rule).


class Outcome:
    __slots__ = ("file", "rel", "verdict", "results", "skipped", "stale")

    def __init__(self, file, rel, verdict, results, skipped, stale):
        self.file, self.rel, self.verdict = file, rel, verdict
        self.results, self.skipped = results, skipped
        # Exclusions that have stopped being true: the engine was run anyway
        # and answered what everybody else answered.  Empty unless
        # audit_exclusions, the only mode that pays to start an excused engine.
        self.stale = stale


def voters(rs: list) -> list:
    """Only engines that actually ran can vote.  An engine that is not
    installed, timed out, or refused the program says nothing about
    correctness, and counting it as a dissenting voice would manufacture
    divergences."""
    return [r for r in rs if r.status == Engine.COMPLETED]


def same_vote(mode, strict: bool, a: Vote, b: Vote) -> bool:
    return (a.verdict == b.verdict and Compare.equal(mode, a.out, b.out)
            and (not strict or Compare.equal(mode, a.err, b.err)))


def classify(mode, strict: bool, votes: list):
    if len(votes) < 2:
        return ("toofew",)
    classes = []                        # [(representative vote, [ids])]
    for eid, v in votes:
        for rep, ids in classes:
            if same_vote(mode, strict, rep, v):
                ids.append(eid)
                break
        else:
            classes.append((v, [eid]))
    if len(classes) == 1:
        return ("agree", classes[0][0])
    # Largest class first: the majority reading is the interesting baseline,
    # and what dissents from it is the finding.  Stable, so ties keep the
    # order in which the classes appeared.
    classes.sort(key=lambda c: -len(c[1]))
    return ("split", classes)


def run(mode, corpus, root: str, engines: list, file: str, rel: str,
        timeout: int = 10, strict: bool = False, audit_exclusions: bool = False) -> Outcome:
    """Is an exclusion still true?

    An exclusion is a claim — "this engine cannot be judged on this file, and
    here is why".  Claims decay: `gaps/gap_key_input_type_check.zy` carried
    `@vm-skip` from a version where the VM could not run it, and every engine
    agrees on it now.  Nothing retires such a marker, because the mechanism
    that honours it is the mechanism that never runs the engine — so the file
    simply stops being tested, silently, for as long as the repository lives.
    `audit` cannot see it either: `audit` is static, and this question needs
    the engines started.  So: run the excused engine anyway, add its vote, and
    if the file still reads as one answer, the exclusion has expired."""
    stdin_file = remove_extension(file) + ".input"
    stdin_file = stdin_file if os.path.exists(stdin_file) else None
    # An engine the corpus excuses for this file is never started.  Running it
    # and discarding the answer would be the same verdict at four times the
    # cost.
    judged = [e for e in engines if Corpus.excused(corpus, e.id, rel, path=file) is None]
    excused = [e for e in engines if Corpus.excused(corpus, e.id, rel, path=file) is not None]
    results = Engine.run_all(judged, file, timeout=timeout, stdin_file=stdin_file) if judged else []
    # The excused engines, run only when asked.  Their answers never enter the
    # verdict: an exclusion that is still true must not be able to turn a green
    # file red just because somebody asked whether it had expired.
    audited = (Engine.run_all(excused, file, timeout=timeout, stdin_file=stdin_file)
               if audit_exclusions and excused else [])

    # Where the corpus sits is not something the program decided, and under
    # --strict a diagnostic quoting an absolute path would otherwise make every
    # engine its own equivalence class on this machine and a different set on
    # the next one.
    def clean(s):
        return Corpus.strip_root(root, Corpus.redact(corpus, s))

    # What an engine said about the program is compared as ZyDDT compares it —
    # no colour, no source excerpt, the line of a location and not its path or
    # column.  Only stderr: stdout is the program's own output.
    def vote_of(r):
        return Vote(clean(r.stdout), Engine.verdict_of(r),
                    Compare.normalise_diagnostics(clean(r.stderr)))

    votes = [(r.eid, vote_of(r)) for r in voters(results)]
    skipped = [(r.eid, ("status", r.status)) for r in results if r.status != Engine.COMPLETED]
    for e in excused:
        rule = Corpus.excused(corpus, e.id, rel, path=file)
        if rule is not None:
            skipped.append((e.id, ("excused", rule)))
    verdict = classify(mode, strict, votes)

    # An exclusion is stale when adding the excused engine's vote leaves the
    # file reading as one answer — which requires the file to agree WITHOUT it
    # too, so a split file never reports its exclusions as expired.
    #
    # Judged strictly whatever the run asked for, and that is the whole
    # difficulty of this check.  The ordinary comparison reads stdout and the
    # verdict CATEGORY, not the diagnostic text — so two engines that refuse a
    # program for completely unrelated reasons look identical:
    # `stdlib_db_type_err.zy` is `db: expected String name` on the CLI and
    # `std/db is not available in the web playground` in the browser, and both
    # are an empty stdout and a runtime error.  Under the loose reading this
    # reports "the exclusion has expired" about an engine that still has no
    # ODBC, and somebody deletes a rule that was true.  An exclusion says the
    # engine CANNOT BE JUDGED here; retiring it needs the strong claim — same
    # answer, same words — not the weak one.
    #
    # `toofew` is included, and it is the case that matters most.  With two
    # engines and one excused there is no verdict at all, so requiring `agree`
    # here would have made this check blind exactly where the markers it audits
    # come from — `@vm-skip` was born in a two-engine runner.  A file whose only
    # exclusion has expired is a file NOTHING tests.
    stale = []
    if verdict[0] in ("agree", "toofew"):
        for r in audited:
            if r.status != Engine.COMPLETED:
                continue
            if classify(mode, True, votes + [(r.eid, vote_of(r))])[0] == "agree":
                rule = Corpus.excused(corpus, r.eid, rel, path=file)
                if rule is not None:
                    stale.append((r.eid, rule))
    return Outcome(file, rel, verdict, results, skipped, stale)
