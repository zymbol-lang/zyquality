"""A deliberately small regular-expression subset: literals, `.`, character
classes, the three repetition operators, groups and alternation.

Two things in zyq need pattern matching.  Redaction was five `sed` expressions
inside vm_compare.sh, which meant only that runner applied them.  Typed golden
wildcards (`***int***`) were Python regexes inside expected_compare.sh, which
fell back to a plain glob when python3 was absent — quietly turning "an integer
goes here" into "anything at all goes here".  Both now come from here, and the
wildcard table is something `corpus.toml` declares instead of something a
runner hard-codes.

Not supported, on purpose: backreferences, lookaround, non-greedy quantifiers,
`{n,m}`, anchors.  Nothing zyq compares needs them, and each one is a way for a
pattern to do something surprising to a corpus of several hundred files.

Why this parses its own syntax instead of handing the pattern to `re`: the two
languages look alike and are not.  `\\d` here is a literal `d`, not a digit;
`.` and every class match one *byte*, not one character, which is what makes a
`+` run of non-space bytes keep a UTF-8 sequence intact.  So the pattern is
parsed here, with this subset's rules and error messages, and the tree is then
compiled to a bytes regex for `re` to run — the engine is Python's, the
language is zyq's.

Two semantic details are kept deliberately, because the OCaml matcher this
replaced had them and every config was written against it:

- `is_match` asks whether the *first* match the greedy search finds spans the
  whole string.  That is not `re.fullmatch`: `a|ab` against `ab` is false here,
  because the first alternative matches and the match ends early.
- A repetition never accepts an iteration that consumed nothing.  `re` agrees
  whenever the repeated thing cannot match the empty string — every pattern in
  the configs — and differs when it can (`(a*)+b` against `b`).  A pattern
  whose repetition body can match empty is therefore run by a direct
  backtracking matcher with the original rules instead of by `re`.
"""

import re
import sys

from .text import from_bytes, to_bytes


class Error(Exception):
    pass


UNBOUNDED = sys.maxsize

# Nodes, as tuples:
#   ("lit", byte)  ("any",)  ("cls", negated, [(lo, hi), ...])
#   ("rep", node, min, max)  ("alt", [seq, seq, ...])    a seq is a list of nodes


def _ch(b: int) -> str:
    return from_bytes(bytes([b]))


def _esc(b: int) -> int:
    # \n \t \r \0, and anything else is the character itself: \. \[ \\ \*
    return {ord("n"): 10, ord("t"): 9, ord("r"): 13, ord("0"): 0}.get(b, b)


class Rx:
    __slots__ = ("src", "prog", "_re", "_slow")

    def __init__(self, src: str, prog: list):
        self.src = src
        self.prog = prog
        self._slow = _has_nullable_rep(prog)
        self._re = None if self._slow else re.compile(_emit_seq(prog), re.DOTALL)


def parse(src: str) -> Rx:
    s = to_bytes(src)
    n = len(s)
    pos = 0

    def peek():
        return s[pos] if pos < n else None

    def parse_class():
        nonlocal pos
        pos += 1                                  # at '['
        neg = peek() == ord("^")
        if neg:
            pos += 1
        ranges = []
        first = True
        while True:
            c = peek()
            if c is None:
                raise Error(f"unterminated [class] in {src}")
            if c == ord("]") and not first:
                pos += 1
                break
            first = False
            if c == ord("\\") and pos + 1 < n:
                pos += 2
                lo = _esc(s[pos - 1])
            else:
                pos += 1
                lo = c
            # `a-z`, but a trailing `-` before `]` is a literal dash
            if peek() == ord("-") and pos + 1 < n and s[pos + 1] != ord("]"):
                pos += 1
                if s[pos] == ord("\\") and pos + 1 < n:
                    pos += 2
                    hi = _esc(s[pos - 1])
                else:
                    pos += 1
                    hi = s[pos - 1]
                if hi < lo:
                    raise Error(f"reversed range {_ch(lo)}-{_ch(hi)} in {src}")
                ranges.insert(0, (lo, hi))
            else:
                ranges.insert(0, (lo, lo))
        if not ranges:
            raise Error(f"empty [class] in {src}")
        return ("cls", neg, ranges)

    # alt := seq ('|' seq)* ; stops at ')' or end of input
    def parse_alt():
        nonlocal pos
        branches = [parse_seq()]
        while peek() == ord("|"):
            pos += 1
            branches.append(parse_seq())
        return branches

    def parse_seq():
        acc = []
        while True:
            c = peek()
            if c is None or c in (ord("|"), ord(")")):
                return acc
            acc.append(parse_rep())

    def parse_rep():
        nonlocal pos
        a = parse_atom()
        c = peek()
        if c == ord("*"):
            pos += 1
            return ("rep", a, 0, UNBOUNDED)
        if c == ord("+"):
            pos += 1
            return ("rep", a, 1, UNBOUNDED)
        if c == ord("?"):
            pos += 1
            return ("rep", a, 0, 1)
        return a

    def parse_atom():
        nonlocal pos
        c = peek()
        if c == ord("("):
            pos += 1
            alts = parse_alt()
            if peek() != ord(")"):
                raise Error(f"unclosed ( in {src}")
            pos += 1
            return ("alt", alts)
        if c == ord("["):
            return parse_class()
        if c == ord("."):
            pos += 1
            return ("any",)
        if c == ord("\\"):
            if pos + 1 >= n:
                raise Error(f"trailing backslash in {src}")
            pos += 2
            return ("lit", _esc(s[pos - 1]))
        if c is None or c in (ord(")"), ord("|")):
            raise Error(f"unexpected end of pattern in {src}")
        if c in (ord("*"), ord("+"), ord("?")):
            raise Error(f"`{chr(c)}` with nothing to repeat in {src}")
        pos += 1
        return ("lit", c)

    alts = parse_alt()
    if pos != n:
        raise Error(f"unbalanced ) in {src}")
    prog = alts[0] if len(alts) == 1 else [("alt", alts)]
    return Rx(src, prog)


# ------------------------------------------------------------ compiling to re

def _nullable(nd) -> bool:
    k = nd[0]
    if k in ("lit", "any", "cls"):
        return False
    if k == "rep":
        return nd[2] == 0 or _nullable(nd[1])
    return any(all(_nullable(x) for x in seq) for seq in nd[1])


def _has_nullable_rep(seq) -> bool:
    for nd in seq:
        if nd[0] == "rep":
            if _nullable(nd[1]) or _has_nullable_rep([nd[1]]):
                return True
        elif nd[0] == "alt":
            if any(_has_nullable_rep(b) for b in nd[1]):
                return True
    return False


def _byte(b: int) -> bytes:
    return b"\\x%02x" % b


def _emit(nd) -> bytes:
    k = nd[0]
    if k == "lit":
        return _byte(nd[1])
    if k == "any":
        return b"[^\\n]"
    if k == "cls":
        body = b"".join(_byte(lo) if lo == hi else _byte(lo) + b"-" + _byte(hi)
                        for lo, hi in nd[2])
        return b"[" + (b"^" if nd[1] else b"") + body + b"]"
    if k == "rep":
        op = b"*" if (nd[2], nd[3]) == (0, UNBOUNDED) else b"+" if nd[2] == 1 else b"?"
        return b"(?:" + _emit(nd[1]) + b")" + op
    return b"(?:" + b"|".join(_emit_seq(seq) for seq in nd[1]) + b")"


def _emit_seq(seq) -> bytes:
    return b"".join(_emit(nd) for nd in seq)


# ------------------------------------------------- the direct matcher (rare)

def _in_class(neg, ranges, c):
    hit = any(lo <= c <= hi for lo, hi in ranges)
    return not hit if neg else hit


def _m_seq(nodes, k0, s, i, k):
    """Backtracking, greedy, continuation-passing.  [k] receives the index just
    past the match and decides whether the rest of the pattern is happy with
    it; returning False makes this node give back characters and try again."""
    if k0 == len(nodes):
        return k(i)
    return _m_node(nodes[k0], s, i, lambda j: _m_seq(nodes, k0 + 1, s, j, k))


def _m_node(nd, s, i, k):
    n = len(s)
    kind = nd[0]
    if kind == "lit":
        return i < n and s[i] == nd[1] and k(i + 1)
    if kind == "any":
        return i < n and s[i] != 10 and k(i + 1)
    if kind == "cls":
        return i < n and _in_class(nd[1], nd[2], s[i]) and k(i + 1)
    if kind == "alt":
        return any(_m_seq(seq, 0, s, i, k) for seq in nd[1])
    inner, lo, hi = nd[1], nd[2], nd[3]

    # Consume as much as possible first, then hand back one repetition at a
    # time.  [j > i2] refuses a repetition that consumed nothing, which is the
    # only way this can fail to terminate.
    def go(count, i2):
        return ((count < hi and _m_node(inner, s, i2, lambda j: j > i2 and go(count + 1, j)))
                or (count >= lo and k(i2)))
    return go(0, i)


def _slow_match_at(r: Rx, s: bytes, i: int):
    out = []

    def k(j):
        out.append(j)
        return True
    limit = sys.getrecursionlimit()
    sys.setrecursionlimit(max(limit, 20 * len(s) + 1000))
    try:
        _m_seq(r.prog, 0, s, i, k)
    finally:
        sys.setrecursionlimit(limit)
    return out[0] if out else None


def _slow_match_between(r: Rx, s: bytes, i: int, stop: int) -> bool:
    limit = sys.getrecursionlimit()
    sys.setrecursionlimit(max(limit, 20 * len(s) + 1000))
    try:
        return _m_seq(r.prog, 0, s, i, lambda j: j == stop)
    finally:
        sys.setrecursionlimit(limit)


# ----------------------------------------------------------------- matching

def match_at(r: Rx, s: bytes, i: int):
    """Match anchored at [i]; returns where the match ended.  Longest first,
    since the matcher is greedy, and the first match found is the answer."""
    if r._slow:
        return _slow_match_at(r, s, i)
    m = r._re.match(s, i)
    return m.end() if m else None


def match_between(r: Rx, s: bytes, i: int, stop: int) -> bool:
    """Match anchored at [i] and required to end exactly at [stop]."""
    if r._slow:
        return _slow_match_between(r, s, i, stop)
    return r._re.fullmatch(s, i, stop) is not None


def is_match(r: Rx, s) -> bool:
    b = to_bytes(s) if isinstance(s, str) else s
    j = match_at(r, b, 0)
    return j is not None and j == len(b)


def search(r: Rx, s: bytes, start: int):
    """Leftmost match at or after [start]."""
    if r._slow:
        for i in range(start, len(s) + 1):
            j = _slow_match_at(r, s, i)
            if j is not None:
                return (i, j)
        return None
    m = r._re.search(s, start)
    return (m.start(), m.end()) if m else None


def replace_all(r: Rx, with_: str, s: str) -> str:
    """Replace every non-overlapping match with [with_].  A zero-width match
    would loop forever, so it advances one byte and keeps the original
    character — patterns that can match nothing are a config mistake, not a
    reason to hang."""
    b = to_bytes(s)
    w = to_bytes(with_)
    n = len(b)
    out = []
    i = 0
    while i <= n:
        hit = search(r, b, i)
        if hit is None:
            out.append(b[i:])
            break
        st, en = hit
        out.append(b[i:st])
        if en == st:
            if st < n:
                out.append(b[st:st + 1])
            i = st + 1
        else:
            out.append(w)
            i = en
    return from_bytes(b"".join(out))


def source(r: Rx) -> str:
    return r.src
