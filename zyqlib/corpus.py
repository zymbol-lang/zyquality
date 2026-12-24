"""What the corpus knows about itself: which files an engine may be judged on,
what in an output the program did not decide, and what a golden marker stands
for.

All three used to be properties of whoever was running the tests.  A file the
browser engine cannot execute was excluded inside test_runner.mjs, so another
engine counted it as a divergence; a trace id vm_compare.sh redacted was
compared verbatim by everything else.  Here they are properties of the corpus,
read once from `corpus.toml`, and every command in zyq sees the same ones.
"""

import os

from . import rx as Rx
from . import toml as Toml
from .text import to_bytes, trim


class Rule:
    __slots__ = ("pat", "engines", "tag", "reason")

    def __init__(self, pat, engines, tag, reason):
        self.pat = pat              # glob over the corpus-relative path
        self.engines = engines      # [] means every engine
        self.tag = tag
        self.reason = reason


class Redaction:
    __slots__ = ("rx", "with_", "why")

    def __init__(self, rx, with_, why):
        self.rx, self.with_, self.why = rx, with_, why


class Wildcard:
    __slots__ = ("marker", "rxw")

    def __init__(self, marker, rxw):
        self.marker, self.rxw = marker, rxw


class GoldenSpec:
    """How a golden was recorded.  Most were recorded by running the program;
    the ones under errors/semantic/ were recorded by *checking* it, because
    those files are supposed to fail and running them proves nothing."""
    __slots__ = ("gpat", "via", "by")

    def __init__(self, gpat, via, by):
        self.gpat, self.via, self.by = gpat, via, by


class Corpus:
    __slots__ = ("rules", "redactions", "wildcards", "goldens")

    def __init__(self, rules=None, redactions=None, wildcards=None, goldens=None):
        self.rules = rules or []
        self.redactions = redactions or []
        self.wildcards = wildcards or []      # longest marker first
        self.goldens = goldens or []


def empty() -> Corpus:
    return Corpus()


# ------------------------------------------------------------------- globs

def glob_match(pat: str, s: str) -> bool:
    """`?` one character, `*` any run within a path segment, `**` any run
    across segments.  Segment-aware because `stdlib/*.zy` must not reach into
    `stdlib/nested/x.zy` — an exclusion that silently widens is how a real
    failure gets skipped.  Over bytes, as the paths are on disk."""
    return _glob(to_bytes(pat), to_bytes(s), 0, 0)


_STAR, _QMARK, _SLASH = ord("*"), ord("?"), ord("/")


def _glob(p: bytes, s: bytes, pi: int, si: int) -> bool:
    pn, sn = len(p), len(s)
    while True:
        if pi >= pn:
            return si >= sn
        c = p[pi]
        if c == _STAR:
            if pi + 1 < pn and p[pi + 1] == _STAR:
                # `**` crosses separators
                return any(_glob(p, s, pi + 2, k) for k in range(si, sn + 1))
            k = si
            while True:
                if _glob(p, s, pi + 1, k):
                    return True
                if k < sn and s[k] != _SLASH:
                    k += 1
                else:
                    return False
        if c == _QMARK:
            if not (si < sn and s[si] != _SLASH):
                return False
        elif not (si < sn and c == s[si]):
            return False
        pi += 1
        si += 1


# -------------------------------------------------------------------- load

def load(path: str) -> Corpus:
    where = os.path.basename(path)
    if not os.path.exists(path):
        return empty()
    rules, reds, wilds, golds = [], [], [], []
    for t in Toml.parse(path):
        if t.name == "golden":
            Toml.reject_unknown(where, t, ["match", "via", "by"])
            via = Toml.str_(where, t, "via")
            via = "run" if via is None else via
            if via not in ("run", "check"):
                Toml.err(f"{where} line {t.line}: `via` must be run or check, not {via}")
            golds.append(GoldenSpec(Toml.str_exn(where, t, "match"), via,
                                    Toml.str_exn(where, t, "by")))
        elif t.name == "rule":
            Toml.reject_unknown(where, t, ["match", "engines", "tag", "reason"])
            tag = Toml.str_(where, t, "tag")
            rules.append(Rule(
                Toml.str_exn(where, t, "match"),
                Toml.list_(where, t, "engines"),
                "" if tag is None else tag,
                # An exclusion whose reason nobody wrote down is
                # indistinguishable from a bug someone hid, so it is not optional.
                Toml.str_exn(where, t, "reason")))
        elif t.name == "redact":
            Toml.reject_unknown(where, t, ["find", "with", "reason"])
            src = Toml.str_exn(where, t, "find")
            try:
                r = Rx.parse(src)
            except Rx.Error as m:
                Toml.err(f"{where} line {t.line}: bad `find`: {m}")
            reds.append(Redaction(r, Toml.str_exn(where, t, "with"),
                                  Toml.str_exn(where, t, "reason")))
        elif t.name == "wildcard":
            Toml.reject_unknown(where, t, ["name", "pattern"])
            name = Toml.str_exn(where, t, "name")
            src = Toml.str_exn(where, t, "pattern")
            try:
                r = Rx.parse(src)
            except Rx.Error as m:
                Toml.err(f"{where} line {t.line}: bad `pattern`: {m}")
            wilds.append(Wildcard("***" + name + "***", r))
        else:
            Toml.err(f"{where} line {t.line}: unknown table [[{t.name}]]")
    # Longest marker first, so `***float***` is recognised before `***int***`
    # and the built-in `****` never shadows a typed marker.  A stable sort, so
    # markers of one length keep their file order.
    wilds.sort(key=lambda w: -len(to_bytes(w.marker)))
    return Corpus(rules, reds, wilds, golds)


# ------------------------------------------------------- the in-file marker

# A `.zy` file may declare its own exclusion in its first lines:
#
#   // @zyq-skip: reason                 every engine
#   // @zyq-skip zyjs,zyvm: reason       only those
#
# corpus.toml is the right place for a file in the shared corpus.  This is for
# a corpus that lives in another repository and travels with its files — the
# playground's example pool is `web/examples/`, and a rule about it belongs next
# to it, not in a config zyquality owns.
#
# It replaces two markers that meant almost the same thing and were read by one
# runner each: `@vm-skip` in vm_compare.sh and `@skip-parity` in
# test_runner.mjs.  Both are still recognised, and each excuses *the engine it
# was about* rather than all of them.  Each lived in a two-engine runner, where
# "skip this engine" and "skip this file" are indistinguishable — so reading
# them as "every engine" looks equivalent and silently removes the file from the
# four-engine comparison as well.

MARKER_NAMES = [
    ("@zyq-skip", []),            # engines named in the marker, or all
    ("@vm-skip", ["zyvm"]),       # vm_compare.sh: the VM could not run this
    ("@skip-parity", ["zyjs"]),   # test_runner.mjs: the browser engine could not
]


def read_header(path: str) -> list:
    """The file's leading comment block: every `//` line and blank line before
    the first statement.

    Deliberately not "the first N lines".  N was 10, and the first file to
    carry a marker had a fourteen-line header explaining why — so the marker
    sat just past the window and did nothing, silently.  Stopping at the first
    statement is precise in both directions: a header may be as long as it
    likes, and a `//` comment further down the file can never trigger a skip."""
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        return []
    out = []
    lines = data.split(b"\n")
    if lines and lines[-1] == b"":
        lines.pop()                 # a final newline does not start a line
    for raw in lines:
        l = raw.decode("utf-8", "surrogateescape")
        t = trim(l)
        if t == "" or t.startswith("//"):
            out.append(l)
        else:
            break
    return out


def marker_in(path: str):
    """The engines a file's own marker applies to ([] meaning all) and its
    reason, or None."""
    def find_marker(l):
        for name, implied in MARKER_NAMES:
            # The marker has to be in a comment; anywhere else it is program text.
            if trim(l).startswith("//"):
                at = l.find(name)
                if at >= 0:
                    return implied, at + len(name)
        return None

    for l in read_header(path):
        hit = find_marker(l)
        if hit is None:
            continue
        implied, k = hit
        rest = l[k:]
        # `[engines]: reason`, or just `: reason`, or nothing at all.
        c = rest.find(":")
        if c < 0:
            named, why = [], trim(rest)
        else:
            head = trim(rest[:c])
            why = trim(rest[c + 1:])
            named = [e for e in (trim(x) for x in head.split(",")) if e != ""]
        # A legacy marker carries its engine with it; `@zyq-skip` carries none,
        # so what the author wrote is what applies.
        return (named if named else implied), why
    return None


# ------------------------------------------------------------------ queries

def excused(c: Corpus, engine: str, rel: str, path: str = None):
    """Why [engine] may not be judged on [rel], if it may not.  [path] is the
    file itself, so its own marker can be read; omit it and only corpus.toml
    counts."""
    for r in c.rules:
        if (not r.engines or engine in r.engines) and glob_match(r.pat, rel):
            return r
    if path is None:
        return None
    m = marker_in(path)
    if m is not None:
        engines, why = m
        if not engines or engine in engines:
            return Rule(rel, engines, "IN_FILE", why)
    return None


def excused_everywhere(c: Corpus, rel: str, path: str = None):
    """Excluded for every engine — the file's output is not a function of the
    program, so there is nothing to compare."""
    for r in c.rules:
        if not r.engines and glob_match(r.pat, rel):
            return r
    if path is None:
        return None
    m = marker_in(path)
    if m is not None and not m[0]:
        return Rule(rel, [], "IN_FILE", m[1])
    return None


def golden_via(c: Corpus, rel: str) -> str:
    """How this file's golden was recorded — the last matching [[golden]]
    wins, so a general rule can be written first and narrowed afterwards."""
    via = "run"
    for g in c.goldens:
        if glob_match(g.gpat, rel):
            via = g.via
    return via


def golden_by(c: Corpus, rel: str):
    """Which engine's answer this golden is.  A golden is not a neutral truth —
    it is one engine printing one thing on one day — so judging a second engine
    against it answers the consensus question in a noisier way.  `zyq expect`
    therefore defaults to the recording engine."""
    by = None
    for g in c.goldens:
        if glob_match(g.gpat, rel):
            by = g.by
    return by


def tags(c: Corpus) -> list:
    return sorted({r.tag for r in c.rules if r.tag != ""}, key=to_bytes)


def redact(c: Corpus, s: str) -> str:
    for r in c.redactions:
        s = Rx.replace_all(r.rx, r.with_, s)
    return s


def strip_root(root: str, s: str) -> str:
    """Where the corpus happens to sit on this machine is not something a
    program decided, so it is removed from every diagnostic before comparing.

    This is not cosmetic.  47 goldens carried the path the corpus had the day
    they were recorded, which made them pass in exactly one checkout, on one
    machine, run from one directory.  Stripping the root leaves the
    corpus-relative path, which is the part that means something and the part
    that is the same everywhere."""
    root = root if root.endswith("/") else root + "/"
    if len(root) <= 1:
        return s
    return s.replace(root, "")


def dead_rules(c: Corpus, files: list) -> list:
    """A rule that matches nothing describes a file somebody deleted or
    renamed.  Left unreported it becomes a rule nobody dares remove, which is
    how the SKIP_SET in test_runner.mjs reached 40 entries with at least one
    path that no longer existed."""
    return [r for r in c.rules if not any(glob_match(r.pat, f) for f in files)]


# --------------------------------------------------- golden-line matching

# A golden line is matched against the whole actual line: text outside a
# marker is literal, a marker stands for whatever its pattern accepts.
#
# Implemented directly rather than by building one big regex, because the
# literal parts must stay literal — a golden containing `[1, 2]` or `(a|b)` is
# text, and compiling it as a pattern would make those characters mean
# something they do not.

def split_line(c: Corpus, golden: bytes) -> list:
    """Segments: ("text", bytes), ("wild", rx) or ("any",)."""
    n = len(golden)
    segs, buf = [], bytearray()
    markers = [(to_bytes(w.marker), w.rxw) for w in c.wildcards]

    def flush():
        if buf:
            segs.append(("text", bytes(buf)))
            buf.clear()
    i = 0
    while i < n:
        for m, r in markers:
            if golden.startswith(m, i):
                flush()
                segs.append(("wild", r))
                i += len(m)
                break
        else:
            if golden.startswith(b"****", i):
                flush()
                segs.append(("any",))
                i += 4
            else:
                buf.append(golden[i])
                i += 1
    flush()
    return segs


def line_matches(c: Corpus, golden: str, actual: str) -> bool:
    if "***" not in golden:
        return golden == actual
    a = to_bytes(actual)
    an = len(a)
    segs = split_line(c, to_bytes(golden))

    # Backtracking over the segment list.  A wildcard is greedy, so it is asked
    # where it could stop and the rest of the line decides: trying every end
    # point keeps a greedy `+` from eating text a later literal segment needs.
    def go(k, i):
        if k == len(segs):
            return i == an
        seg = segs[k]
        if seg[0] == "text":
            t = seg[1]
            return a.startswith(t, i) and go(k + 1, i + len(t))
        for j in range(an, i - 1, -1):
            if (seg[0] == "any" or Rx.match_between(seg[1], a, i, j)) and go(k + 1, j):
                return True
        return False
    return go(0, 0)


def golden_matches(c: Corpus, golden: str, actual: str) -> bool:
    """Whole-output comparison: same number of lines, and every line matching.
    A golden cannot say "and then some more lines"."""
    gl, al = golden.split("\n"), actual.split("\n")
    return len(gl) == len(al) and all(line_matches(c, g, x) for g, x in zip(gl, al))


def first_mismatch(c: Corpus, golden: str, actual: str):
    """The first line that does not match, for the report."""
    gl, al = golden.split("\n"), actual.split("\n")
    for i in range(max(len(gl), len(al))):
        if i >= len(al):
            return (i + 1, gl[i], "<no line>")
        if i >= len(gl):
            return (i + 1, "<no line>", al[i])
        if not line_matches(c, gl[i], al[i]):
            return (i + 1, gl[i], al[i])
    return None
