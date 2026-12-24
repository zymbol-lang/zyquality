"""Golden files: does this engine still print what it printed the day the
`.expected` was recorded?

This is a different question from consensus, and the corpus needs both.
Consensus asks whether the engines agree, which catches a divergence but is
blind to all of them drifting together.  A golden catches the drift and is
blind to nothing else — it only knows what one engine printed once.

Two ways to produce the output, because the corpus holds two kinds of golden:

  run     `zymbol run FILE`, streams merged, warnings stripped.
  check   `zymbol check FILE`, streams merged, ANSI stripped — for files that
          are *supposed* to fail, so running them proves nothing and analysing
          them proves everything.

The output filters below are reproduced exactly, not improved.  Every golden
was recorded through them; a better filter here is a mass regeneration of the
corpus, which is a decision, not a tidy-up.
"""

import os

from . import compare as Compare
from . import corpus as Corpus
from . import engine as Engine
from .text import read_file, remove_extension, to_bytes

# A result per engine is "pass", ("mismatch", (line, golden, actual) | None),
# ("excused", rule) or ("cant", status).
PASS = "pass"


class Outcome:
    __slots__ = ("rel", "per_engine")

    def __init__(self, rel, per_engine):
        self.rel, self.per_engine = rel, per_engine


# ------------------------------------------------------------- filtering

def strip_warnings(s: str) -> str:
    """expected_compare.sh's `strip_warnings`, line for line.

    It drops every blank line and every line starting with three spaces, which
    means a golden cannot represent indented or blank output at all.  That is a
    real limitation of the corpus and it is preserved deliberately: the goldens
    were written through this filter, so relaxing it would fail them in bulk
    without a single engine having changed."""
    return "\n".join(
        l for l in s.split("\n")
        if not (l.startswith("warning:") or l.startswith("  -->") or l.startswith("   ")
                or l.startswith("  =") or l == ""))


# semantic_compare.sh's `strip_ansi`, kept in compare beside the rest of the
# diagnostic normalisation, so there is one of it.
strip_ansi = Compare.strip_ansi


def chomp(s: str) -> str:
    """Both scripts captured with `$(...)`, which drops trailing newlines from
    the command's output and from `cat`ting the golden.  Reproduce it on both
    sides or every single file fails on a newline."""
    return s.rstrip("\n")


def normalise(how: str, r) -> str:
    """The engine is run with the two streams sharing one descriptor, exactly
    as `2>&1` does, so [stdout] already holds both in the order the process
    wrote them."""
    return chomp(strip_warnings(r.stdout) if how == "run" else strip_ansi(r.stdout))


# ------------------------------------------------------------------ running

def golden_path(file: str) -> str:
    return remove_extension(file) + ".expected"


def has_golden(file: str) -> bool:
    return os.path.exists(golden_path(file))


def observed(corpus, root: str, how: str, r) -> str:
    """What an engine printed, reduced to the part the program is responsible
    for: the recorded filter, then the redactions, then the corpus root removed
    from any path it mentions."""
    return Corpus.strip_root(root, Corpus.redact(corpus, normalise(how, r)))


def _stdin_of(file: str):
    f = remove_extension(file) + ".input"
    return f if os.path.exists(f) else None


def run_one(corpus, root: str, how: str, engines: list, file: str, rel: str,
            timeout: int = 10) -> Outcome:
    stdin_file = _stdin_of(file)
    golden = chomp(read_file(golden_path(file)))
    # Only pay for the engines that are actually going to be judged.
    judged = [e for e in engines if Corpus.excused(corpus, e.id, rel, path=file) is None]
    excused = [e for e in engines if Corpus.excused(corpus, e.id, rel, path=file) is not None]
    results = (Engine.run_all(judged, file, timeout=timeout, stdin_file=stdin_file,
                              how=how, merge=True) if judged else [])
    per = {}
    for r in results:
        if r.status == Engine.COMPLETED:
            actual = observed(corpus, root, how, r)
            if Corpus.golden_matches(corpus, golden, actual):
                per.setdefault(r.eid, PASS)
            else:
                per.setdefault(r.eid, ("mismatch", Corpus.first_mismatch(corpus, golden, actual)))
        else:
            per.setdefault(r.eid, ("cant", r.status))
    for e in excused:
        rule = Corpus.excused(corpus, e.id, rel, path=file)
        per.setdefault(e.id, ("excused", rule) if rule is not None
                       else ("cant", Engine.UNAVAILABLE))
    # Keep the caller's engine order.
    return Outcome(rel, [(e.id, per[e.id]) for e in engines if e.id in per])


def is_failure(v) -> bool:
    return isinstance(v, tuple) and v[0] == "mismatch"


def failed(o: Outcome) -> bool:
    return any(is_failure(v) for _, v in o.per_engine)


# ------------------------------------------------------------ regeneration

WROTE, UNCHANGED = "wrote", "unchanged"


def record(corpus, root: str, how: str, e, file: str, timeout: int = 10):
    """Recording a golden is how the corpus is maintained, so it belongs here
    rather than in a script beside the interpreter.

    Deliberately one engine at a time and never a default: a golden is one
    engine's answer, and which engine recorded it is the whole meaning of the
    file.  Returns WROTE, UNCHANGED or ("cannot", status)."""
    r = Engine.run(e, file, timeout=timeout, stdin_file=_stdin_of(file), how=how, merge=True)
    if r.status != Engine.COMPLETED:
        return ("cannot", r.status)
    out = observed(corpus, root, how, r)
    path = golden_path(file)
    old = chomp(read_file(path)) if os.path.exists(path) else "\x00"
    if old == out:
        return UNCHANGED
    with open(path, "wb") as f:
        f.write(to_bytes(out) + b"\n")
    return WROTE
