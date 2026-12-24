"""Reporting.

A divergence report is read by a person deciding which engine to fix, so it has
to show *what each engine said*, not just that they differed.  The summary line
is the part a CI log keeps.
"""

import sys

from . import engine as Engine
from . import golden as Golden
from .text import from_bytes, to_bytes, trim

use_colour = True


def out(s: str):
    sys.stdout.write(s)


def c(code: str, s: str) -> str:
    return f"\x1b[{code}m{s}\x1b[0m" if use_colour else s


def red(s):
    return c("0;31", s)


def green(s):
    return c("0;32", s)


def yellow(s):
    return c("1;33", s)


def cyan(s):
    return c("0;36", s)


def bold(s):
    return c("1", s)


def dim(s):
    return c("2", s)


def preview(s: str, width: int = 58) -> str:
    """Outputs are shown inline, so they must be short and single-line.  The
    width counts bytes, as it always did."""
    s = "\\n".join(trim(s).split("\n"))
    if s == "":
        return dim("<empty>")
    b = to_bytes(s)
    if len(b) <= width:
        return s
    return from_bytes(b[:width - 1]) + "…"


def status_note(st: str) -> str:
    return "" if st == Engine.COMPLETED else st


def skip_note(w) -> str:
    if w[0] == "status":
        return status_note(w[1])
    r = w[1]
    return "excused" + ("" if r.tag == "" else " [" + r.tag + "]")


def class_preview(v) -> str:
    """An engine that printed nothing usually printed a *reason* on stderr.
    Showing `<empty>` for it would hide the most informative line in the
    report — the tree-walker's overflow error is the whole finding in
    pow_overflow."""
    if trim(v.out) != "":
        body = preview(v.out)
    elif trim(v.err) != "":
        body = dim("stderr: ") + preview(v.err, width=46)
    else:
        body = preview(v.out)
    return body if v.verdict == Engine.OK else red("ERROR ") + body


def _skips(o) -> str:
    return ", ".join(f"{eid}: {skip_note(w)}" for eid, w in o.skipped)


def print_divergence(o):
    if o.verdict[0] != "split":
        return
    out(f"\n{red('DIVERGE')} {bold(o.rel)}\n")
    for v, ids in o.verdict[1]:
        out(f"    {','.join(ids):<22} {class_preview(v)}\n")
    if o.skipped:
        out(f"    {dim('(' + _skips(o) + ')')}\n")


def print_verbose(o):
    k = o.verdict[0]
    if k == "agree":
        out(f"  {green('AGREE')}  {o.rel}\n")
    elif k == "toofew":
        out(f"  {yellow('FEW')}   {o.rel}  "
            f"{dim('no engine ran it' if not o.skipped else _skips(o))}\n")
    else:
        print_divergence(o)


# ------------------------------------------------------------------ summary

class Tally:
    def __init__(self):
        self.agree = 0
        self.split = 0
        self.toofew = 0
        self.per_engine_skips = {}


def new_tally() -> Tally:
    return Tally()


def record(t: Tally, o):
    k = o.verdict[0]
    if k == "agree":
        t.agree += 1
    elif k == "split":
        t.split += 1
    else:
        t.toofew += 1
    for eid, _ in o.skipped:
        t.per_engine_skips[eid] = t.per_engine_skips.get(eid, 0) + 1


def rule() -> str:
    """A function, not a value.  As a value it was evaluated when the module
    was loaded — before `--no-colour` and `--json` had been read — so every
    report carried a bold escape in its separator whatever the flags said."""
    return bold("─────────────────────────────────────────────")


def print_summary(t: Tally, total: int):
    out(f"\n{rule()}\n")
    out(f"{bold('consensus')}  {total} files: {green(str(t.agree))} agree, "
        f"{(red if t.split > 0 else green)(str(t.split))} diverge, "
        f"{t.toofew} with too few engines\n")
    if t.per_engine_skips:
        parts = [f"{eid} {n}" for eid, n in
                 sorted(t.per_engine_skips.items(), key=lambda kv: to_bytes(kv[0]))]
        out(f"{dim('did not run')}      {dim('  ·  '.join(parts))}\n")


# ------------------------------------------------------------------ goldens

def _judged(o) -> list:
    return [(eid, v) for eid, v in o.per_engine
            if v == Golden.PASS or Golden.is_failure(v)]


def print_golden(o, verbose: bool):
    bad = [(eid, v) for eid, v in o.per_engine if Golden.is_failure(v)]
    if bad:
        out(f"\n{red('STALE')} {bold(o.rel)}\n")
        for eid, v in bad:
            if v[1] is not None:
                ln, g, a = v[1]
                out(f"    {eid:<8} {dim('first difference at line')} {ln}\n")
                out(f"        {dim('golden|')} {preview(g, width=64)}\n")
                out(f"        {dim('actual|')} {preview(a, width=64)}\n")
            else:
                out(f"    {eid:<8} {dim('differs, but no line does')}\n")
    elif verbose:
        # Only an engine that was compared against the golden can match it.  A
        # file every engine is excused from was never checked, and the summary
        # already counts it as `unchecked` — printing MATCH beside it read
        # "nothing ran" as "nothing failed", the one thing this tool exists not
        # to do.
        judged = _judged(o)
        if not judged:
            out(f"  {yellow('UNCHECKED')}  {o.rel}  "
                f"{dim('no engine was compared against this golden')}\n")
        else:
            out(f"  {green('MATCH')}  {o.rel}  {dim(','.join(e for e, _ in judged))}\n")


class GTally:
    def __init__(self):
        self.gpass = 0
        self.gfail = 0
        self.gskip = 0
        self.gnone = 0      # every engine excused or missing: nothing was checked


def new_gtally() -> GTally:
    return GTally()


def grecord(t: GTally, o):
    judged = _judged(o)
    if not judged:
        t.gnone += 1
    elif Golden.failed(o):
        t.gfail += 1
    else:
        t.gpass += 1
    t.gskip += len(o.per_engine) - len(judged)


def print_gsummary(t: GTally, total: int, how: str):
    out(f"\n{rule()}\n")
    out(f"{bold('expect')}  {total} goldens via `{how}`: {green(str(t.gpass))} match, "
        f"{(red if t.gfail > 0 else green)(str(t.gfail))} stale, {t.gnone} unchecked\n")
    if t.gskip > 0:
        out(f"{dim('engine-file pairs excused or unavailable')}   {dim(str(t.gskip))}\n")


# --------------------------------------------------------------------- JSON

def json_escape(s: str) -> str:
    res = []
    for ch in s:
        if ch == '"':
            res.append('\\"')
        elif ch == "\\":
            res.append("\\\\")
        elif ch == "\n":
            res.append("\\n")
        elif ch == "\r":
            res.append("\\r")
        elif ch == "\t":
            res.append("\\t")
        elif ord(ch) < 0x20:
            res.append("\\u%04x" % ord(ch))
        else:
            res.append(ch)
    return "".join(res)


def json_of_outcome(o) -> str:
    parts = [f'{{"file":"{json_escape(o.rel)}",']
    k = o.verdict[0]
    if k == "agree":
        parts.append('"verdict":"agree"')
    elif k == "toofew":
        parts.append('"verdict":"too_few"')
    else:
        parts.append('"verdict":"diverge","classes":[')
        cls = []
        for v, ids in o.verdict[1]:
            cls.append('{"engines":[%s],"verdict":"%s","stdout":"%s","stderr":"%s"}' % (
                ",".join(f'"{i}"' for i in ids), Engine.verdict_name(v.verdict),
                json_escape(v.out), json_escape(v.err)))
        parts.append(",".join(cls))
        parts.append("]")
    if o.skipped:
        parts.append(',"skipped":{')
        parts.append(",".join(f'"{eid}":"{json_escape(skip_note(w))}"' for eid, w in o.skipped))
        parts.append("}")
    parts.append("}")
    return "".join(parts)
