"""Small text helpers every module needs, so each one means the same thing.

`trim` exists because Python's `str.strip()` removes far more than spaces:
vertical tab, the C1 controls, NO-BREAK SPACE and every other Unicode space.
A golden line or a stderr line that differs only in one of those would compare
equal after `strip()` and unequal byte for byte.  zyq trims exactly what it
always trimmed: space, tab, newline, carriage return and form feed.
"""

import os

_BLANKS = " \t\n\r\x0c"


def trim(s: str) -> str:
    return s.strip(_BLANKS)


def to_bytes(s: str) -> bytes:
    return s.encode("utf-8", "surrogateescape")


def from_bytes(b: bytes) -> str:
    return b.decode("utf-8", "surrogateescape")


def read_file(path: str) -> str:
    with open(path, "rb") as f:
        return from_bytes(f.read())


def concat(d: str, p: str) -> str:
    """`Filename.concat`: join with exactly one separator."""
    return d + p if d.endswith("/") else d + "/" + p


def remove_extension(path: str) -> str:
    """The path without the extension of its last component, if it has one."""
    base, ext = os.path.splitext(path)
    return base if ext else path


def is_digit(c: str) -> bool:
    # ASCII only: `str.isdigit` accepts every script's digits.
    return "0" <= c <= "9"


def path_key(p: str) -> bytes:
    """Sort key that orders paths by their bytes, as the filesystem has them."""
    return os.fsencode(p)
