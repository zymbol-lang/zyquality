"""Engines: what they are, and how to run one over a file.

An engine is anything that turns a source file into stdout.  Some run Zymbol;
the rest run their own language and exist to be an oracle — a source of truth
that does not depend on any Zymbol implementation being right.
"""

import functools
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time

from . import toml as Toml
from .text import concat, from_bytes, remove_extension, trim


class Engine:
    __slots__ = ("id", "cmd", "check_cmd", "lang", "oracle", "desc", "unsupported", "build")

    def __init__(self, id, cmd, check_cmd, lang, oracle, desc, unsupported, build):
        self.id = id
        self.cmd = cmd                  # argv; {file} and {exe} are substituted
        self.check_cmd = check_cmd      # argv for static checking; [] if none
        self.lang = lang                # "zymbol" for engines under test
        self.oracle = oracle
        self.desc = desc
        # A stderr line starting with one of these means "this engine cannot
        # run this program".  Without it a missing feature reads as a wrong
        # answer, which is a different thing and must be reported differently.
        self.unsupported = unsupported
        self.build = build              # compile step for engines that need one

    def with_cmds(self, cmd, check_cmd):
        return Engine(self.id, cmd, check_cmd, self.lang, self.oracle, self.desc,
                      self.unsupported, self.build)


# --------------------------------------------------------------- the root

# Everything zyq reads — engines.toml, corpus/, corpus.toml, reject/ — lives
# under one directory, and the engine commands are written relative to it.
#
# This used to be the process's current directory, which meant zyq only worked
# when run from inside zyquality/.  That is fine for a tool you run by hand and
# fatal for one that other repositories' test scripts delegate to:
# `bash interpreter/tests/scripts/vm_compare.sh` runs from interpreter/, and
# `../web/tests/run_one.mjs` resolved from there points at nothing.
root = os.getcwd()

# Where the `zyq` launcher lives, set by it.  Used to find the root when
# nothing else names it.
launcher_dir = None


def set_root(d: str):
    global root
    root = d


def under(p: str) -> str:
    return p if os.path.isabs(p) else concat(root, p)


def guess_root():
    """Where zyq lives, if it can tell — the directory of the launcher, with
    symbolic links resolved, when an engines.toml sits there."""
    d = launcher_dir
    if d is not None and os.path.exists(concat(d, "engines.toml")):
        return d
    return None


# -------------------------------------------------------------------- load

def expand_env(s: str) -> str:
    """`${NAME:-default}` in an engine command, expanded from the environment.

    This exists because the release gate has to be able to point the suite at
    an *installed* package rather than at the build tree —
    `ZYMBOL_BIN=/usr/bin/zymbol` is how vm_compare.sh did it, and a wrapper
    that delegates here has to keep that working or the .deb verification stops
    testing the .deb.

    Only this one form is supported.  A bare `$NAME` with no default would let
    a typo expand to the empty string and silently run the wrong thing."""
    n = len(s)
    out = []
    i = 0
    while i < n:
        if i + 1 < n and s[i] == "$" and s[i + 1] == "{":
            close = s.find("}", i)
            if close < 0:
                out.append(s[i])
                i += 1
                continue
            body = s[i + 2:close]
            k = body.find(":")
            if k >= 0 and k + 1 < len(body) and body[k + 1] == "-":
                name, dflt = body[:k], body[k + 2:]
            else:
                name, dflt = body, ""
            v = os.environ.get(name)
            out.append(v if v else dflt)
            i = close + 1
        else:
            out.append(s[i])
            i += 1
    return "".join(out)


def load_engines(path: str) -> list:
    where = os.path.basename(path)
    engines = []
    for t in Toml.parse(path):
        if t.name != "engine":
            Toml.err(f"{where} line {t.line}: unknown table [[{t.name}]]")
        Toml.reject_unknown(where, t, ["id", "cmd", "check_cmd", "lang", "desc", "oracle",
                                       "build", "unsupported"])
        cmd = Toml.list_(where, t, "cmd")
        if not cmd:
            Toml.err(f"{where} line {t.line}: [[engine]] has an empty `cmd`")
        lang = Toml.str_(where, t, "lang")
        desc = Toml.str_(where, t, "desc")
        engines.append(Engine(
            Toml.str_exn(where, t, "id"), cmd, Toml.list_(where, t, "check_cmd"),
            "zymbol" if lang is None else lang,
            Toml.bool_(where, t, "oracle", False),
            "" if desc is None else desc,
            Toml.list_(where, t, "unsupported"),
            Toml.str_(where, t, "build")))
    for e in engines:
        if sum(1 for x in engines if x.id == e.id) > 1:
            Toml.err(f"{where}: two engines share the id `{e.id}`")

    # Commands are written relative to the root, and engines run with their cwd
    # in a scratch directory (see sandbox_of).  Resolve those paths once, here,
    # and against the root rather than against the caller's cwd.
    def fix(a):
        if a and a[0] != "/" and "/" in a:
            p = concat(root, a)
            # Only rewrite what actually resolves: `{file}` and friends contain
            # no slash, and a genuine PATH lookup should stay a PATH lookup.
            return p if os.path.exists(p) else a
        return a
    out = []
    for e in engines:
        cmd = [fix(expand_env(a)) for a in e.cmd]
        check = [fix(expand_env(a)) for a in e.check_cmd]
        out.append(e.with_cmds(cmd, check))
    return out


# ------------------------------------------------------------------ running

COMPLETED = "ok"            # ran to completion, whatever it printed
UNSUPPORTED = "unsupported"  # the engine refused the program
TIMEOUT = "timeout"
UNAVAILABLE = "unavailable"  # the engine itself is not installed


def status_name(st: str) -> str:
    return st


class Result:
    __slots__ = ("eid", "stdout", "stderr", "code", "wall_ms", "status")

    def __init__(self, eid, stdout, stderr, code, wall_ms, status):
        self.eid, self.stdout, self.stderr = eid, stdout, stderr
        self.code, self.wall_ms, self.status = code, wall_ms, status


# Did the engine reject the program, as opposed to running it and printing an
# error message?  Comparing stdout alone cannot tell those apart, and the two
# are the whole difference between "the engines agree" and "one of them refuses
# to compile what the others run" — the shape of the `@:label!` bug.
#
# A non-zero exit is the primary signal.  The secondary one exists because some
# engines print a diagnostic and still exit 0.
ERROR_PREFIXES = [
    "error", "error[", "Runtime error", "Parse error", "Lex error",
    "Compile error", "VM compile error", "Semantic error",
]

OK = "OK"
FAILED = "ERROR"


def verdict_name(v: str) -> str:
    return v


# ---------------------------------------------------------------- plumbing

def subst(file: str, exe: str, s: str) -> str:
    return s.replace("{file}", file).replace("{exe}", exe)


# Data a program reads from beside it, copied into every sandbox before it runs
# (`--fixture`, declared per application in project/apps.toml).  A suite that
# reads `源文件/计算器.zy` relative to where it runs found an empty directory
# here, and ZyAudit's goldens recorded the shell's "No such file" as if it were
# the audit (D9, 2026-09-30).  Copied rather than run in place, so what a suite
# writes still lands in the scratch directory and nowhere else.
fixtures = []


def sandbox_of() -> str:
    """Every engine runs in a scratch directory of its own.

    Without this, a program that writes a file — the std/io and std/db tests
    do — has the engines racing over the same paths, and the loser reports a
    divergence that says nothing about the language.  Isolation makes the
    comparison about the program, not about who got there first."""
    d = os.path.join(tempfile.gettempdir(),
                     "zyq_%d_%d" % (os.getpid(), random.getrandbits(30)))
    try:
        os.mkdir(d, 0o700)
    except FileExistsError:
        pass
    for f in fixtures:
        if subprocess.call(["cp", "-R", f, d]) != 0:
            sys.stderr.write(f"zyq: could not copy fixture {f}\n")
            sys.stderr.flush()
    return d


def rm_rf(path: str):
    # Never follows a symbolic link out of the sandbox: a program that left a
    # link to a directory gets the link removed, not the directory's contents.
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path, ignore_errors=True)
    else:
        try:
            os.remove(path)
        except OSError:
            pass


def is_unsupported(e: Engine, stderr: str) -> bool:
    return bool(e.unsupported) and any(
        trim(line).startswith(p) for line in stderr.split("\n") for p in e.unsupported)


def looks_like_error(stderr: str) -> bool:
    return any(trim(line).startswith(p) for line in stderr.split("\n") for p in ERROR_PREFIXES)


def verdict_of(r: Result) -> str:
    if r.code != 0:
        return FAILED
    if looks_like_error(r.stderr):
        return FAILED
    return OK


def status_of(e: Engine, code: int, stderr: str) -> str:
    if code == 124:
        return TIMEOUT
    if code in (126, 127):
        return UNAVAILABLE
    if is_unsupported(e, stderr):
        return UNSUPPORTED
    return COMPLETED


# Which argv to use.  "run" executes the program; "check" asks the engine to
# analyse it without running it, which is a different question and not every
# engine can answer it.

def argv_for(e: Engine, how: str) -> list:
    return e.cmd if how == "run" else e.check_cmd


def can(e: Engine, how: str) -> bool:
    return bool(argv_for(e, how))


def argv_of(e: Engine, how: str, file: str) -> list:
    """The argv one engine runs one file with.  One place, for the sequential
    runner and the parallel one: `{keys}` was first expanded in only one of
    them, and every golden taken through the other ran `zymbol run {keys} x.zy`.

    `{keys}` is `--keys x.keys` when a key script sits beside `x.zy`, and
    nothing otherwise — the way `x.input` becomes stdin.  A full-screen program
    then runs on a virtual screen and leaves its last frame as output (D11)."""
    stem = remove_extension(file)
    exe, keys = stem + ".exe", stem + ".keys"
    out = []
    for a in argv_for(e, how):
        if a == "{keys}":
            if os.path.exists(keys):
                out += ["--keys", keys]
        else:
            out.append(subst(file, exe, a))
    return out


def _exit_code(rc: int) -> int:
    # A process killed by a signal reports it the way a shell does.
    return 128 - rc if rc < 0 else rc


def _absolute(file: str) -> str:
    return file if os.path.isabs(file) else concat(os.getcwd(), file)


@functools.lru_cache(maxsize=None)
def _tool(name: str) -> str:
    # By its path: Windows looks in System32 before PATH, and the `timeout` there
    # is another program.
    return shutil.which(name) or name


def _start(argv, timeout, box, stdin_file, merge):
    """Start one engine with its streams in files.  [merge] sends stderr to the
    same descriptor as stdout, which is what a shell `2>&1` does.  Golden files
    need it and consensus must not have it.

    The difference is not cosmetic.  Concatenating the two streams afterwards
    puts everything stdout said before anything stderr said, and that is not
    the order the program produced: stderr is unbuffered, stdout is
    block-buffered when it is a pipe, so a diagnostic normally lands *before*
    output the program printed earlier.  One golden in the corpus records
    exactly that ordering, and reconstructing it after the fact is impossible —
    the two pipes no longer know who wrote first."""
    fd_out, out_f = tempfile.mkstemp(prefix="zyq", suffix=".out")
    fd_err, err_f = tempfile.mkstemp(prefix="zyq", suffix=".err")
    full = [_tool("timeout"), str(timeout), _tool("env"), "-C", box] + argv
    fin = open(stdin_file if stdin_file and os.path.exists(stdin_file) else os.devnull, "rb")
    try:
        # Sharing the descriptor is what makes the interleaving real: both
        # streams append to one file, in the order the process wrote them.
        p = subprocess.Popen(full, stdin=fin, stdout=fd_out,
                             stderr=fd_out if merge else fd_err)
    except OSError:
        p = None
    finally:
        fin.close()
        os.close(fd_out)
        os.close(fd_err)
    return p, out_f, err_f


def _collect(p, out_f, err_f, box, merge):
    rc = _exit_code(p.wait())
    with open(out_f, "rb") as f:
        so = from_bytes(f.read())
    if merge:
        se = ""
    else:
        with open(err_f, "rb") as f:
            se = from_bytes(f.read())
    _cleanup(out_f, err_f, box)
    return so, se, rc


def _cleanup(out_f, err_f, box):
    for f in (out_f, err_f):
        try:
            os.remove(f)
        except OSError:
            pass
    rm_rf(box)


def run(e: Engine, file: str, timeout: int = 10, stdin_file: str = None,
        how: str = "run", merge: bool = False) -> Result:
    """Run one engine over one file.  [timeout] is seconds; the coreutils
    `timeout` does the enforcing, which keeps signal handling out of this
    process.

    Sequential, and therefore the honest timer: run_all below starts every
    engine at once, which is far faster but makes the engines compete for CPU.
    Consensus does not care about wall time, benchmarking cares about nothing
    else, so the two modes use different functions on purpose."""
    file = _absolute(file)
    argv = argv_of(e, how, file)
    if not argv:
        return Result(e.id, "", "no command for this mode", 127, 0.0, UNAVAILABLE)
    box = sandbox_of()
    t0 = time.time()
    p, out_f, err_f = _start(argv, timeout, box, stdin_file, merge)
    if p is None:
        _cleanup(out_f, err_f, box)
        wall_ms = (time.time() - t0) * 1000.0
        return Result(e.id, "", f"{argv[0]}: not found", 127, wall_ms, UNAVAILABLE)
    so, se, code = _collect(p, out_f, err_f, box, merge)
    wall_ms = (time.time() - t0) * 1000.0
    # With the streams merged there is no separate stderr to inspect, so the
    # diagnostics that classify the result are looked for in the one stream
    # there is.
    return Result(e.id, so, se, code, wall_ms, status_of(e, code, so if merge else se))


def run_all(engines: list, file: str, timeout: int = 10, stdin_file: str = None,
            how: str = "run", merge: bool = False) -> list:
    """Start every engine on the same file at once, then collect.  Four engines
    in the time of the slowest, which is what makes sweeping the corpus
    bearable.  The wall time recorded here is not a benchmark figure — the
    processes are competing — and nothing in consensus mode reads it."""
    file = _absolute(file)
    started = []
    for e in engines:
        argv = argv_of(e, how, file)
        if not argv:
            started.append((e, None))
            continue
        box = sandbox_of()
        p, out_f, err_f = _start(argv, timeout, box, stdin_file, merge)
        if p is None:
            _cleanup(out_f, err_f, box)
            started.append((e, None))
        else:
            started.append((e, (p, out_f, err_f, box)))
    results = []
    for e, st in started:
        if st is None:
            results.append(Result(e.id, "", "could not start", 127, 0.0, UNAVAILABLE))
            continue
        p, out_f, err_f, box = st
        so, se, code = _collect(p, out_f, err_f, box, merge)
        results.append(Result(e.id, so, se, code, 0.0,
                              status_of(e, code, so if merge else se)))
    return results


def probe(e: Engine, timeout: int = 5) -> Result:
    """Is this engine usable?  Probed by running it on an empty file, and the
    bar is that it *succeeds*: an empty program prints nothing and exits 0 in
    every engine, so anything else means the command is wrong, not that the
    program is.

    Exit code alone is not enough.  A driver script whose own dependency is
    missing exits 1 with a message on stderr — which looks exactly like an
    engine that ran and rejected the program.  Pointing the JavaScript engine
    at a driver that had been deleted made it "run" every file, print nothing
    and fail, and consensus dutifully reported 589 divergences against an
    engine that had never started.  A gate that can be misconfigured into
    confident wrongness is worse than one that admits it cannot run."""
    fd, path = tempfile.mkstemp(prefix="zyq_probe", suffix=".zy" if e.lang == "zymbol" else "")
    os.close(fd)
    try:
        return run(e, path, timeout=timeout)
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def available(e: Engine, timeout: int = 5) -> bool:
    r = probe(e, timeout)
    return r.status == COMPLETED and r.code == 0
