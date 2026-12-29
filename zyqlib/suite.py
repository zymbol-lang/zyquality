"""Suites that are scripts rather than questions zyq asks itself.

Some things the corpus needs checking for are not differential — only one
engine has a formatter — and some cannot be asked through a pipe at all,
because `<<|` needs a real terminal.  Those are shell and Python scripts, and
the point of registering them here is that `zyq suite` becomes the one command
that means "run the tests".

Before this they were spread across three repositories with no common entry
point.  Each was documented.  None was in a gate.
"""

import os
import shlex
import subprocess
import sys

from . import toml as Toml
from .text import concat


class Spec:
    __slots__ = ("id", "cmd", "desc", "needs", "gate")

    def __init__(self, id, cmd, desc, needs, gate):
        self.id = id
        self.cmd = cmd          # argv, relative to the root
        self.desc = desc
        self.needs = needs
        self.gate = gate        # does a failure make the whole run red


# An outcome is "passed", ("failed", code) or ("skipped", what was missing).
PASSED = "passed"


def load(path: str) -> list:
    where = os.path.basename(path)
    if not os.path.exists(path):
        return []
    specs = []
    for t in Toml.parse(path):
        if t.name != "suite":
            Toml.err(f"{where} line {t.line}: unknown table [[{t.name}]]")
        Toml.reject_unknown(where, t, ["id", "cmd", "desc", "needs", "gate"])
        cmd = Toml.list_(where, t, "cmd")
        if not cmd:
            Toml.err(f"{where} line {t.line}: [[suite]] has an empty `cmd`")
        desc = Toml.str_(where, t, "desc")
        specs.append(Spec(Toml.str_exn(where, t, "id"), cmd, "" if desc is None else desc,
                          Toml.list_(where, t, "needs"), Toml.bool_(where, t, "gate", True)))
    for s in specs:
        if sum(1 for x in specs if x.id == s.id) > 1:
            Toml.err(f"{where}: two suites share the id `{s.id}`")
    return specs


def _on_path(prog: str) -> bool:
    return subprocess.call(["sh", "-c", 'command -v "$1" >/dev/null 2>&1', "sh", prog]) == 0


def _env_or(name: str, dflt: str) -> str:
    v = os.environ.get(name)
    return v if v else dflt


def missing(root: str, need: str):
    """Is [need] satisfied?  Returns None when it is, or what is missing.

    A suite whose needs are absent is skipped and said so, never counted as a
    pass: a gate must not read "nothing ran" as "nothing failed"."""
    if need == "zymbol":
        b = _env_or("ZYMBOL_BIN", "zymbol")
        return None if _on_path(b) or os.path.exists(b) else f"zymbol ({b})"
    if need in ("python3", "node", "valgrind"):
        return None if _on_path(need) else need
    if need == "zymbol-lsp":
        # The language server is a separate binary from the CLI and is
        # overridden separately, the same way engines.toml overrides an engine.
        b = _env_or("ZYMBOL_LSP_BIN", "zymbol-lsp")
        return None if _on_path(b) or os.path.exists(b) else f"zymbol-lsp ({b})"
    if need == "tty":
        # The pty is allocated by the script, which checks for python3's pty
        # module itself.  Nothing to test from here, so this need never blocks.
        return None
    if need == "interpreter":
        return None if os.path.exists(concat(root, "../interpreter")) else "the interpreter/ checkout"
    # A suite that lives in a sibling repository.  Without this its runner is
    # simply not there, the shell answers 127, and the suite is reported as a
    # FAILURE — which reads as "the formatter broke" when what happened is that
    # nobody cloned it.  Absent is absent: skipped, and said so.
    if need == "zyfmtcheck":
        return (None if os.path.exists(concat(root, "../ZyFmtCheck/bin/zyfmtcheck"))
                else "the ZyFmtCheck/ checkout")
    if need == "zyddt":
        return None if os.path.exists(concat(root, "../ZyDDT/bin/zyddt")) else "the ZyDDT/ checkout"
    if need == "go":
        return None if os.path.exists(concat(root, "../GO/net.zy")) else "the GO/ checkout"
    if need == "serpiente":
        return None if os.path.exists(concat(root, "../serpiente/red.zy")) else "the serpiente/ checkout"
    if need == "aprende_zymbol":
        return (None if os.path.exists(concat(root, "../aprende_zymbol/index.html"))
                else "the aprende_zymbol/ checkout")
    if need == "web":
        # The web repository's own tests.  `ZYQ_WEB_DIR` moves it, as the
        # script that runs them reads it.
        d = concat(_env_or("ZYQ_WEB_DIR", concat(root, "../web")), "tests")
        return None if os.path.exists(d) else "the web/ checkout"
    return f"unknown requirement `{need}`"


def unmet(root: str, s: Spec) -> list:
    return [m for m in (missing(root, n) for n in s.needs) if m is not None]


def run(root: str, s: Spec):
    """Run one suite, with its output going straight to the terminal: these
    scripts have reports of their own, and swallowing them to reprint a summary
    would lose the part that says which file failed."""
    gone = unmet(root, s)
    if gone:
        return ("skipped", ", ".join(gone))
    # The child writes straight to the inherited descriptor while zyq's own
    # output sits in a buffer, so without this the suite's report appears
    # *before* the header announcing it.
    sys.stdout.flush()
    sys.stderr.flush()
    line = "cd %s && %s" % (shlex.quote(root), " ".join(shlex.quote(a) for a in s.cmd))
    code = subprocess.call(["/bin/sh", "-c", line])
    if code < 0:
        code = 128 - code
    return PASSED if code == 0 else ("failed", code)
