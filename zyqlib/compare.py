"""Comparing two outputs.

"Are these the same answer?" has three useful readings, and picking the wrong
one either hides bugs or invents them:

- exact    byte for byte.  The default, because for text, collections and
           error messages "close" means nothing.
- lines    exact, ignoring trailing whitespace per line.
- numeric  numbers compared with a tolerance, everything between them compared
           exactly.  For floating point only — two engines that disagree on an
           *integer* have a bug, not a rounding difference.

Why ULP and not a fixed epsilon: an absolute epsilon is far too permissive near
zero (1e-9 swallows the entire interesting range) and far too strict at 1e18
(where consecutive doubles are 256 apart).  Counting representable doubles
between two values is scale-free.
"""

import math
import re
import struct

from .text import is_digit, trim

# A mode is ("exact",), ("lines",) or ("numeric", tol); a tol is ("ulp", n) or
# ("relative", r).
EXACT = ("exact",)
LINES = ("lines",)


def mode_name(m) -> str:
    if m[0] == "numeric":
        tol = m[1]
        return f"numeric({tol[1]} ulp)" if tol[0] == "ulp" else "numeric(%g)" % tol[1]
    return m[0]


def parse_mode(name: str, tol=("ulp", 1)):
    if name == "exact":
        return EXACT
    if name == "lines":
        return LINES
    if name == "numeric":
        return ("numeric", tol)
    return None


_INT = re.compile(r"[+-]?[0-9]+\Z")


def parse_tol(s: str):
    s = trim(s)
    if s == "":
        return None
    if len(s) > 3 and s.endswith("ulp"):
        k = trim(s[:-3])
        return ("ulp", int(k)) if _INT.match(k) else None
    try:
        return ("relative", float(s))
    except ValueError:
        return None


# ---------------------------------------------------------------- tokenising

def tokenize(s: str) -> list:
    """Split a string into number and non-number runs.  A number is an optional
    sign, digits, an optional fraction and an optional exponent — the shapes
    every engine here prints.  Tokens are ("num", text) or ("txt", text)."""
    n = len(s)
    toks, buf = [], []
    i = 0
    while i < n:
        # A `-` starts a number only when a digit follows and the previous
        # character cannot end one, so `3-4` stays three tokens.
        starts_num = is_digit(s[i]) or (
            s[i] == "-" and i + 1 < n and is_digit(s[i + 1])
            and (i == 0 or not (is_digit(s[i - 1]) or s[i - 1] == ".")))
        if starts_num:
            if buf:
                toks.append(("txt", "".join(buf)))
                buf = []
            start = i
            if s[i] == "-":
                i += 1
            while i < n and is_digit(s[i]):
                i += 1
            if i < n and s[i] == "." and i + 1 < n and is_digit(s[i + 1]):
                i += 1
                while i < n and is_digit(s[i]):
                    i += 1
            if i < n and s[i] in "eE":
                save = i
                i += 1
                if i < n and s[i] in "+-":
                    i += 1
                if i < n and is_digit(s[i]):
                    while i < n and is_digit(s[i]):
                        i += 1
                else:
                    i = save
            toks.append(("num", s[start:i]))
        else:
            buf.append(s[i])
            i += 1
    if buf:
        toks.append(("txt", "".join(buf)))
    return toks


# ------------------------------------------------------------ number compare

def ulp_distance(a: float, b: float) -> float:
    """Distance in representable doubles.  Ordering the IEEE-754 bit patterns
    as signed magnitudes makes consecutive doubles differ by exactly 1."""
    if a == b:
        return 0.0
    if math.isnan(a) or math.isnan(b):
        return math.inf

    def key(f):
        bits = struct.unpack("<q", struct.pack("<d", f))[0]
        return bits if bits >= 0 else -(1 << 63) - bits
    d = key(a) - key(b)
    d = ((d + (1 << 63)) % (1 << 64)) - (1 << 63)      # int64 arithmetic wraps
    return abs(float(d))


def looks_integer(s: str) -> bool:
    return not ("." in s or "e" in s or "E" in s)


def num_equal(tol, a: str, b: str) -> bool:
    if a == b:
        return True
    if looks_integer(a) and looks_integer(b):
        # Integers are exact by definition.  Two engines printing different
        # integers is a defect, never a precision artefact -- so the tolerance
        # deliberately does not apply here.
        return False
    try:
        x, y = float(a), float(b)
    except ValueError:
        return False
    if tol[0] == "ulp":
        return ulp_distance(x, y) <= float(tol[1])
    d = abs(x - y)
    scale = max(abs(x), abs(y))
    return d <= tol[1] * max(scale, 1.0)


# --------------------------------------------------------------- comparison

def strip_trailing_ws(s: str) -> str:
    return "\n".join(l.rstrip(" \t\r") for l in s.split("\n"))


def equal(mode, a: str, b: str) -> bool:
    if mode[0] == "exact":
        return a == b
    if mode[0] == "lines":
        return strip_trailing_ws(a) == strip_trailing_ws(b)
    xs, ys = tokenize(a), tokenize(b)
    if len(xs) != len(ys):
        return False
    for (kx, x), (ky, y) in zip(xs, ys):
        if kx != ky:
            return False
        if kx == "txt" and x != y:
            return False
        if kx == "num" and not num_equal(mode[1], x, y):
            return False
    return True


def first_difference(a: str, b: str):
    """The first place two outputs stop agreeing, for the report."""
    la, lb = a.split("\n"), b.split("\n")
    for i in range(max(len(la), len(lb))):
        x = la[i] if i < len(la) else "<no line>"
        y = lb[i] if i < len(lb) else "<no line>"
        if i >= len(la) or i >= len(lb) or x != y:
            return (i + 1, x, y)
    return None


# -------------------------------------------------------- diagnostic text

# What an engine says ABOUT a program — stderr — normalised the way ZyDDT
# normalises it (ZyDDT/engines.toml, [normalise]), so `--strict` and
# `--audit-exclusions` compare what the engines said and not how each one drew
# it.  Without this, every diagnostic of the Rust CLI and of the browser engine
# differed by construction: the CLI writes ANSI colour into a pipe and draws the
# source line under every message, and the browser engine does neither.  That
# difference was answered with exclusions — eight ANSI_FORMAT rules — and an
# exclusion compared this way can never expire, so they hid four real
# divergences behind a reason that was about colour.
#
# Applied to stderr only.  stdout is what the program printed, and some
# programs print escapes on purpose: the TUI cases are made of them.

def strip_ansi(s: str) -> str:
    """`sed 's/\\x1b\\[[0-9;]*m//g'`"""
    n = len(s)
    out = []
    i = 0
    while i < n:
        if s[i] == "\x1b" and i + 1 < n and s[i + 1] == "[":
            j = i + 2
            while j < n and (s[j] == ";" or is_digit(s[j])):
                j += 1
            if j < n and s[j] == "m":
                i = j + 1
                continue
        out.append(s[i])
        i += 1
    return "".join(out)


def _is_blank(c: str) -> bool:
    return c in " \t\r"


def is_excerpt(l: str) -> bool:
    """`  12 | >> x ¶` and `     |    ^^^`: the excerpt the Rust engines draw
    under a diagnostic.  The same fact drawn twice."""
    n = len(l)
    i = 0
    while i < n and _is_blank(l[i]):
        i += 1
    while i < n and is_digit(l[i]):
        i += 1
    while i < n and _is_blank(l[i]):
        i += 1
    return i < n and l[i] == "|"


def _all_digits(s: str) -> bool:
    return s != "" and all(is_digit(c) for c in s)


def normalise_location(l: str):
    """`--> path:12:4`, `--> path:12` and `--> line 12` all become `--> 12`.
    The path is where the corpus sits on this machine; the column only two of
    the three engines can produce (ZyDDT: keep_location = "line",
    compare_column = false).  A location this does not recognise is kept,
    never dropped."""
    t = trim(l)
    if len(t) < 3 or t[:3] != "-->":
        return None
    rest = trim(t[3:])
    if len(rest) > 5 and rest[:5] == "line ":
        return "--> " + trim(rest[5:])
    parts = list(reversed(rest.split(":")))
    if len(parts) >= 3 and _all_digits(parts[0]) and _all_digits(parts[1]):
        return "--> " + parts[1]
    if len(parts) >= 2 and _all_digits(parts[0]):
        return "--> " + parts[0]
    return "--> " + rest


def _pathish(c: str) -> bool:
    return (("a" <= c <= "z") or ("A" <= c <= "Z") or is_digit(c)
            or c in "_.~-/" or ord(c) >= 0x80)


def normalise_paths(s: str) -> str:
    """A path inside the text of a message becomes its last component: an
    absolute path, or one ending in `.zy` (ZyDDT's PATHISH).  `failed to parse
    module … in '/home/…/m/x.zy'` against `… in 'm/x.zy'` was one engine
    printing an absolute path and another a relative one.  A module name like
    `std/math` is neither, and is information, so it is kept."""
    n = len(s)
    out = []
    i = 0
    while i < n:
        if _pathish(s[i]):
            j = i
            while j < n and _pathish(s[j]):
                j += 1
            tok = s[i:j]
            k = tok.rfind("/")
            last = tok[k + 1:] if k >= 0 else tok
            absolute = len(tok) > 1 and tok[0] == "/"
            zy = tok.endswith(".zy") and "/" in tok
            out.append(last if last != "" and (absolute or zy) else tok)
            i = j
        else:
            out.append(s[i])
            i += 1
    return "".join(out)


def normalise_diagnostics(s: str) -> str:
    out = []
    for l in strip_ansi(s).split("\n"):
        if trim(l) == "" or is_excerpt(l):
            continue
        loc = normalise_location(l)
        out.append(loc if loc is not None else normalise_paths(trim(l)))
    return "\n".join(out)
