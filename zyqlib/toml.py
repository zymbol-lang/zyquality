"""A tiny reader for the shape zyq's config files use: arrays of tables holding
strings, booleans and string arrays.

Why not a real TOML parser: it would be the project's first external
dependency, for four config files whose entire vocabulary is `[[table]]` and
`key = value`.  Python's own `tomllib` would read them, but it accepts far more
than these files use and fails with its own messages; this reader is the one
the configs were written against, and it fails the way they expect.

What a hand-rolled reader owes its users is loud failure.  Every line that is
not understood raises, with the line number — a config reader that skips what
it cannot parse turns a typo into a silently missing rule, and a missing
exclusion rule reads as a bug in the language.
"""

import os

from .text import read_file, trim


class Error(Exception):
    pass


def err(msg: str):
    raise Error(msg)


class Table:
    __slots__ = ("name", "line", "keys")

    def __init__(self, name: str, line: int):
        self.name = name        # the [[name]] it appeared under
        self.line = line        # where the table started, for messages
        self.keys = []          # (key, value) in file order; value is str | bool | list


# ------------------------------------------------------------------ scalars

def unquote(line: int, s: str) -> str:
    """TOML has two string forms and zyq's configs need both.  A basic string,
    in double quotes, honours backslash escapes; a literal string, in single
    quotes, does not.  The literal form is what makes a character class such as
    a negated-double-quote run writable in corpus.toml without a second layer
    of escaping on top of the one the pattern already uses."""
    n = len(s)
    if n >= 2 and s[0] == "'" and s[-1] == "'":
        return s[1:-1]
    if n >= 2 and s[0] == '"' and s[-1] == '"':
        out = []
        i = 1
        while i < n - 1:
            if s[i] == "\\" and i + 1 < n - 1:
                c = s[i + 1]
                if c == "n":
                    out.append("\n")
                elif c == "t":
                    out.append("\t")
                elif c == "r":
                    out.append("\r")
                elif c == "\\":
                    out.append("\\")
                elif c == '"':
                    out.append('"')
                else:
                    err(f"line {line}: unknown escape \\{c}")
                i += 2
            else:
                out.append(s[i])
                i += 1
        return "".join(out)
    err(f"line {line}: expected a quoted string, got: {s}")


def split_top(sep: str, s: str) -> list:
    """Split on commas outside quotes.  Both quote characters open a string,
    and only the matching one closes it, so a comma inside '"a,b"' stays put."""
    parts, buf, quote = [], [], None
    for c in s:
        if quote is not None:
            buf.append(c)
            if c == quote:
                quote = None
        elif c in ('"', "'"):
            quote = c
            buf.append(c)
        elif c == sep:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(c)
    parts.append("".join(buf))
    return parts


def parse_list(line: int, s: str) -> list:
    if len(s) < 2 or s[0] != "[" or s[-1] != "]":
        err(f"line {line}: expected a [list], got: {s}")
    inner = s[1:-1]
    if trim(inner) == "":
        return []
    return [unquote(line, trim(p)) for p in split_top(",", inner)]


def strip_comment(s: str) -> str:
    """Strip a trailing `# comment`, but only outside quotes: a pattern like
    '[0-9]#' is data, not a comment."""
    out, quote = [], None
    for c in s:
        if quote is not None:
            out.append(c)
            if c == quote:
                quote = None
        elif c in ('"', "'"):
            quote = c
            out.append(c)
        elif c == "#":
            break
        else:
            out.append(c)
    return trim("".join(out))


# -------------------------------------------------------------------- files

def is_table_header(l: str) -> bool:
    return len(l) > 4 and l[:2] == "[[" and l[-2:] == "]]"


def parse(path: str) -> list:
    """Parse [path] into the tables it declares, in file order."""
    if not os.path.exists(path):
        err(f"config not found: {path}")
    out, cur = [], None
    for i, raw in enumerate(read_file(path).split("\n")):
        ln = i + 1
        l = trim(raw)
        if l == "" or l[0] == "#":
            continue
        if is_table_header(l):
            if cur is not None:
                out.append(cur)
            cur = Table(l[2:-2], ln)
            continue
        l = strip_comment(l)
        if l == "":
            continue
        eq = l.find("=")
        if eq < 0:
            err(f"line {ln}: expected `key = value`, got: {l}")
        key = trim(l[:eq])
        rhs = trim(l[eq + 1:])
        if rhs == "true":
            v = True
        elif rhs == "false":
            v = False
        elif rhs != "" and rhs[0] == "[":
            v = parse_list(ln, rhs)
        else:
            v = unquote(ln, rhs)
        if cur is None:
            err(f"line {ln}: `{key}` appears before any [[table]]")
        cur.keys.append((key, v))
    if cur is not None:
        out.append(cur)
    return out


# ------------------------------------------------------------------ lookups

_MISSING = object()


def _get(t: Table, k: str):
    # The first occurrence wins, as an association list's lookup does.
    for key, v in t.keys:
        if key == k:
            return v
    return _MISSING


def str_(where: str, t: Table, k: str):
    """[where] names the file so an error says which config is wrong, not just
    which key."""
    v = _get(t, k)
    if v is _MISSING:
        return None
    if isinstance(v, str):
        return v
    err(f"{where} line {t.line}: `{k}` must be a string")


def str_exn(where: str, t: Table, k: str) -> str:
    s = str_(where, t, k)
    if s is None:
        err(f"{where} line {t.line}: [[{t.name}]] has no `{k}`")
    return s


def bool_(where: str, t: Table, k: str, default: bool) -> bool:
    v = _get(t, k)
    if v is _MISSING:
        return default
    if isinstance(v, bool):
        return v
    err(f"{where} line {t.line}: `{k}` must be true or false")


def list_(where: str, t: Table, k: str) -> list:
    v = _get(t, k)
    if v is _MISSING:
        return []
    if isinstance(v, list):
        return v
    err(f"{where} line {t.line}: `{k}` must be a [list]")


def has(t: Table, k: str) -> bool:
    return _get(t, k) is not _MISSING


def reject_unknown(where: str, t: Table, known: list):
    """Any key the caller did not ask about is a mistake — usually a typo in a
    key name, which would otherwise leave the entry silently at its default."""
    for k, _ in t.keys:
        if k not in known:
            err(f"{where} line {t.line}: [[{t.name}]] has no key `{k}`")
