"""ZyQuality — the Zymbol project's point of record for testing.

    zyq engines                    what is installed and what is not
    zyq consensus [opts]           the corpus through every engine
    zyq expect [opts]              the corpus against its .expected goldens
    zyq reject [opts]              forms every engine must refuse
    zyq audit                      the corpus's own hygiene
    zyq selftest                   zyq's matcher, globs and config reader
    zyq suite                      all of the above, one verdict
    zyq show FILE.zy               what each engine says about one file

Exit status is the contract other repositories' test scripts rely on:

    0  everything that could be checked, passed
    1  a real failure — engines disagree, a golden is stale, a form that must
       be refused was accepted
    2  could not run: no engines, bad config, empty corpus.  Never 0: a gate
       must not read "nothing ran" as "nothing failed"
    3  asked for something not implemented yet
"""

import os
import re
import subprocess
import sys
import tempfile
import traceback

from . import compare as Compare
from . import consensus as Consensus
from . import corpus as Corpus
from . import engine as Engine
from . import golden as Golden
from . import report as Report
from . import rx as Rx
from . import suite as Suite
from . import toml as Toml
from .text import concat, path_key, read_file, remove_extension, trim

VERSION = "0.3.0"


class Exit(Exception):
    def __init__(self, code):
        self.code = code


def out(s: str):
    sys.stdout.write(s)


def err_out(s: str):
    sys.stderr.write(s)


# ------------------------------------------------------------- file walking

def _collect(d: str, acc: list):
    if not os.path.exists(d):
        return
    if os.path.isdir(d):
        for entry in os.listdir(d):
            _collect(concat(d, entry), acc)
    elif d.endswith(".zy"):
        acc.append(d)


def zy_files(root: str) -> list:
    acc = []
    _collect(root, acc)
    return sorted(acc, key=path_key)


def relative_to(root: str, path: str) -> str:
    """Paths are reported and matched corpus-relative: `loops/labels/01.zy`,
    not `/home/…/zyquality/corpus/loops/labels/01.zy`.  Every rule in
    corpus.toml is written that way, and so is every line of a report anybody
    has to read."""
    r = root if root.endswith("/") else root + "/"
    return path[len(r):] if path.startswith(r) else path


# ------------------------------------------------------------------ options

class Opts:
    def __init__(self):
        self.corpus = "corpus"
        self.reject_dir = "reject"
        self.engines_file = "engines.toml"
        self.corpus_file = "corpus.toml"
        self.only = []              # engine ids; empty means all
        self.filter = []            # all must match; they narrow
        self.without = []           # tags to drop
        self.verbose = False
        self.json = False
        self.strict = False
        self.audit_exclusions = False
        self.timeout = 10
        self.mode = Compare.EXACT
        self.via = None             # expect: force run | check
        self.regen = False
        self.regen_new = False      # also record files that have no golden
        self.suites_file = "suites.toml"
        self.only_suites = []       # --only: run just these script suites


def split_commas(s: str) -> list:
    return [x for x in s.split(",") if x != ""]


def die(code: int, msg: str):
    sys.stdout.flush()
    err_out("zyq: " + msg + "\n")
    raise Exit(code)


USAGE = """\
ZyQuality — the Zymbol project's point of record for testing

  zyq suite [options]          consensus + goldens + rejections, one verdict
  zyq consensus [options]      run the corpus through every engine
  zyq expect [options]         check the corpus against its .expected goldens
  zyq reject [options]         forms every engine must refuse
  zyq audit                    corpus hygiene: dead rules, orphans, gaps
  zyq excused [--engines a,b]  files corpus.toml excuses, one per line, for scripts
  zyq selftest                 zyq's own matcher, globs and config reader
  zyq suites                   list the script suites and what they need
  zyq engines                  list engines and availability
  zyq show FILE.zy             what each engine says about one file

options:
  --root DIR       where corpus/, engines.toml and corpus.toml live
                   (default: $ZYQ_ROOT, else zyq's own directory)
  --corpus DIR     corpus root (default: <root>/corpus)
  --engines a,b    only these engine ids
  --filter TEXT    only files whose corpus-relative path contains TEXT
                   (repeatable: each one narrows further)
  --without TAG    drop every file tagged TAG in corpus.toml (repeatable)
  --via run|check  expect: force how goldens are produced
  --regen          expect: re-record existing goldens from one named engine
                   (--engines takes exactly one; review the diff)
  --new            with --regen: also record files that have no golden yet
  --mode M         exact | lines | numeric   (default: exact)
  --tol T          numeric tolerance: '2ulp' or '1e-9'
  --strict         consensus: require the error text to match too
  --audit-exclusions  consensus: run the excused engines too and report
                   every exclusion that has stopped being true
  --timeout N      seconds per engine (default: 10)
  --fixture PATH   copy PATH into every engine's scratch directory (repeatable)
  -v, --verbose    show agreeing files too
  --json           machine-readable output
  --only a,b       suite: run only these script suites (fmt, tui, guide, bench)
  --no-colour      plain text
"""


def usage(code: int):
    sys.stdout.flush()
    err_out(USAGE)
    raise Exit(code)


def resolve_root(argv: list) -> str:
    """The root has to be settled before anything else is read, and it is not
    an ordinary option: engines.toml, corpus.toml and corpus/ are all relative
    to it.  Precedence is explicit flag, then environment, then where zyq
    sits, then the current directory."""
    for i, a in enumerate(argv):
        if a == "--root" and i + 1 < len(argv):
            return argv[i + 1]
    d = os.environ.get("ZYQ_ROOT")
    if d:
        return d
    g = Engine.guess_root()
    return g if g is not None else os.getcwd()


def strip_root(argv: list) -> list:
    """--root is global, so it has to be accepted before the subcommand as well
    as after it: a wrapper naturally writes `zyq --root DIR consensus …`, and
    the dispatch below reads the first word as the command."""
    res, i = [], 0
    while i < len(argv):
        if argv[i] == "--root" and i + 1 < len(argv):
            i += 2
        else:
            res.append(argv[i])
            i += 1
    return res


_DECIMAL = re.compile(r"[+-]?[0-9][0-9_]*\Z")
_PREFIXED = re.compile(r"[+-]?0([xX][0-9a-fA-F_]+|[oO][0-7_]+|[bB][01_]+)\Z")


def _int(v: str):
    """An integer as OCaml's `int_of_string` reads one: decimal, or 0x/0o/0b,
    with `_` allowed between digits."""
    if _DECIMAL.match(v):
        return int(v.replace("_", ""), 10)
    if _PREFIXED.match(v):
        return int(v.replace("_", ""), 0)
    return None


def parse_args(argv: list) -> Opts:
    o = Opts()
    tol = ("ulp", 1)
    mode_name = "exact"
    i = 0
    n = len(argv)

    def val():
        return argv[i + 1] if i + 1 < n else None
    while i < n:
        a = argv[i]
        v = val()
        with_value = {"--corpus", "--fixture", "--reject", "--engines-file", "--corpus-file",
                      "--engines", "--filter", "--without", "--via", "--mode", "--tol",
                      "--timeout", "--suites-file", "--only"}
        if a in with_value and v is None:
            err_out("zyq: unknown option: " + a + "\n")
            usage(2)
        if a == "--corpus":
            o.corpus = v
        elif a == "--fixture":
            if not os.path.exists(v):
                die(2, f"--fixture: no such file or directory: {v}")
            v = v if os.path.isabs(v) else concat(os.getcwd(), v)
            Engine.fixtures.append(v)
        elif a == "--reject":
            o.reject_dir = v
        elif a == "--engines-file":
            o.engines_file = v
        elif a == "--corpus-file":
            o.corpus_file = v
        elif a == "--engines":
            o.only = split_commas(v)
        elif a == "--filter":
            o.filter.append(v)
        elif a == "--without":
            o.without += split_commas(v)
        elif a == "--via":
            if v not in ("run", "check"):
                die(2, f"--via takes run or check, not {v}")
            o.via = v
        elif a == "--mode":
            mode_name = v
        elif a == "--tol":
            t = Compare.parse_tol(v)
            if t is None:
                die(2, f"bad tolerance: {v}")
            tol = t
        elif a == "--timeout":
            k = _int(v)
            if k is None or k <= 0:
                die(2, f"bad timeout: {v}")
            o.timeout = k
        elif a == "--suites-file":
            o.suites_file = v
        elif a == "--only":
            o.only_suites += split_commas(v)
        elif a == "--regen":
            o.regen = True
            i += 1
            continue
        elif a == "--new":
            o.regen_new = True
            i += 1
            continue
        elif a in ("-v", "--verbose"):
            o.verbose = True
            i += 1
            continue
        elif a == "--strict":
            o.strict = True
            i += 1
            continue
        elif a == "--audit-exclusions":
            o.audit_exclusions = True
            i += 1
            continue
        elif a == "--json":
            o.json = True
            Report.use_colour = False
            i += 1
            continue
        elif a == "--no-colour":
            Report.use_colour = False
            i += 1
            continue
        elif a in ("-h", "--help"):
            usage(0)
        else:
            err_out("zyq: unknown option: " + a + "\n")
            usage(2)
        i += 2
    m = Compare.parse_mode(mode_name, tol)
    if m is None:
        die(2, f"bad mode: {mode_name}")
    o.mode = m
    return o


# ------------------------------------------------------------------ loading

def load_corpus_cfg(o: Opts):
    try:
        return Corpus.load(Engine.under(o.corpus_file))
    except Toml.Error as m:
        die(2, str(m))
    except Rx.Error as m:
        die(2, f"bad pattern: {m}")


def _all_engines(o: Opts) -> list:
    try:
        return Engine.load_engines(Engine.under(o.engines_file))
    except Toml.Error as m:
        die(2, str(m))


def load_engines(o: Opts, only=None) -> list:
    only = o.only if only is None else only
    every = _all_engines(o)
    for eid in only:
        if not any(e.id == eid for e in every):
            die(2, f"no engine with id '{eid}' in {o.engines_file}")
    if not only:
        # Consensus is about the engines under test.  An oracle runs a
        # different language and has no opinion on what a .zy file prints.
        wanted = [e for e in every if e.lang == "zymbol"]
    else:
        wanted = [e for e in every if e.id in only]
    if not wanted:
        die(2, "no engines selected")
    return wanted


def announce_missing(engines: list) -> list:
    """An engine listed but not installed must be said out loud.  Silently
    comparing three engines when the caller asked for four is how a suite
    reports "all green" for something it never ran."""
    missing = [e for e in engines if not Engine.available(e)]
    if missing:
        sys.stdout.flush()
        err_out(f"{Report.yellow('not installed:')} {', '.join(e.id for e in missing)}\n")
        for e in missing:
            err_out(f"  {e.id:<6} {Report.dim(' '.join(e.cmd))}\n")
        sys.stderr.flush()
    return [e for e in engines if e not in missing]


def corpus_root(o: Opts) -> str:
    return Engine.under(o.corpus)


def select(o: Opts, corpus, root: str) -> list:
    files = zy_files(root)
    if not files:
        die(2, f"no .zy files under {root}\n  point --corpus at the corpus root")

    def keep(f):
        rel = relative_to(root, f)
        if not all(pat in rel for pat in o.filter):
            return False
        if not o.without:
            return True
        r = Corpus.excused(corpus, "*", rel)
        if r is not None:
            return r.tag not in o.without
        # --without must also drop files whose tag applies per engine.  Check
        # every rule, not only the ones excusing everybody.
        return not any(r.tag in o.without and Corpus.glob_match(r.pat, rel)
                       for r in corpus.rules)
    return [f for f in files if keep(f)]


def _stdin_of(file: str):
    f = remove_extension(file) + ".input"
    return f if os.path.exists(f) else None


# -------------------------------------------------------------- subcommands

def cmd_engines(o: Opts) -> int:
    every = _all_engines(o)
    out(f"{'id':<8} {'lang':<8} {'state':<9} {'check':<7} description\n")
    for e in every:
        r = Engine.probe(e)
        ok = r.status == Engine.COMPLETED and r.code == 0
        # Pad before colouring: the escape bytes would count as width.
        if ok:
            plain, paint = "ready", Report.green
        elif r.status == Engine.UNAVAILABLE:
            plain, paint = "missing", Report.red
        else:
            plain, paint = "broken", Report.red
        state = paint(f"{plain:<8}")
        chk = "yes" if Engine.can(e, "check") else Report.dim("no ")
        out(f"{e.id:<8} {e.lang:<8} {state} {chk:<7} {e.desc}\n")
        # An engine that starts and then fails on an empty program is
        # configured wrongly, and saying only "missing" would send someone
        # looking for a binary that is right there.  Show what it said.
        if not ok:
            out(f"         {Report.dim('cmd|')} {' '.join(e.cmd)}\n")
            for l in trim(r.stderr + r.stdout).split("\n")[:3]:
                if trim(l) != "":
                    out(f"         {Report.dim('err|')} {l}\n")
    return 0


def cmd_show(o: Opts, file: str) -> int:
    """What each engine actually said about one file — the tool you reach for
    once consensus has told you something diverges."""
    engines = load_engines(o)
    stdin_file = _stdin_of(file)
    for e in engines:
        r = Engine.run(e, file, timeout=o.timeout, stdin_file=stdin_file)
        verdict = Report.green("OK") if Engine.verdict_of(r) == Engine.OK else Report.red("ERROR")
        out(f"{Report.bold(f'{e.id:<6}')}  {Report.dim(f'exit={r.code:<3}')}  "
            f"{Report.dim(Engine.status_name(r.status))}  {verdict}  {r.wall_ms:.0f} ms\n")
        for label, s in (("out|", r.stdout), ("err|", r.stderr)):
            if trim(s) != "":
                for l in trim(s).split("\n"):
                    if l != "":
                        out(f"    {Report.dim(label)} {l}\n")
    return 0


def cmd_consensus(o: Opts) -> int:
    corpus = load_corpus_cfg(o)
    engines = announce_missing(load_engines(o))
    if len(engines) < 2:
        die(2, f"consensus needs at least two installed engines; {len(engines)} available")
    root = corpus_root(o)
    files = select(o, corpus, root)
    if not o.json:
        out(f"{Report.bold('consensus')} {len(files)} files × {len(engines)} engines "
            f"({', '.join(e.id for e in engines)})"
            f"{Report.dim('  [strict: error text must match]') if o.strict else ''}\n")
    tally = Report.new_tally()
    stale = []
    first = True
    if o.json:
        out('{"outcomes":[')
    for file in files:
        rel = relative_to(root, file)
        res = Consensus.run(o.mode, corpus, root, engines, file, rel, timeout=o.timeout,
                            strict=o.strict, audit_exclusions=o.audit_exclusions)
        for eid, r in res.stale:
            stale.append((rel, eid, r))
        Report.record(tally, res)
        if o.json:
            if not first:
                out(",")
            first = False
            out(Report.json_of_outcome(res))
        elif o.verbose:
            Report.print_verbose(res)
        else:
            Report.print_divergence(res)
    if o.json:
        out('],"summary":{"total":%d,"agree":%d,"diverge":%d,"too_few":%d}}\n'
            % (len(files), tally.agree, tally.split, tally.toofew))
    else:
        Report.print_summary(tally, len(files))
    # An exclusion that has expired is a file nothing tests, wearing a reason
    # that used to be true.  Reported separately from divergences because it is
    # the opposite failure: not "the engines disagree" but "one of them was
    # never asked, and would have agreed".
    if not o.json and stale:
        out(f"\n{Report.yellow('stale exclusion')} {len(stale)} exclusion(s) that have stopped being true:\n")
        for rel, eid, r in stale:
            out(f"  {Report.bold(eid):<9} {rel}\n"
                f"      {Report.dim(f'excused by `{r.pat}` [{r.tag}]')}\n"
                f"      {Report.dim(f'reason: {r.reason}')}\n")
        out(f"  {Report.dim('the engine was run anyway and answered what the others answered')}\n")
    # A divergence is a failure; an engine that could not run is not.  A stale
    # exclusion is: it is coverage that silently went away.
    return 1 if tally.split > 0 or stale else 0


def cmd_regen(o: Opts, corpus, engines: list, root: str, files: list, want_via) -> int:
    """Re-record the goldens.  Separate from checking them on purpose: this is
    the one operation in zyq that writes to the corpus, and it must be
    impossible to reach by accident or without naming the engine whose answer
    is being frozen."""
    if len(engines) != 1:
        die(2, "--regen records one engine's answer, so name exactly one: --engines <id>\n"
               f"  selected: {','.join(e.id for e in engines)}")
    e = engines[0]
    out(f"{Report.bold('regen')} {len(files)} goldens from {Report.bold(e.id)}\n")
    wrote = same = cannot = made = 0
    for file in files:
        rel = relative_to(root, file)
        via = want_via(rel)
        fresh = not Golden.has_golden(file)
        # A file no engine is judged on gets no golden: recording one would
        # create something that is never compared and never noticed when it
        # goes wrong.
        if Corpus.excused_everywhere(corpus, rel, path=file) is not None:
            if o.verbose:
                out(f"  {Report.dim('skip ')} {rel} {Report.dim('excused for every engine')}\n")
        elif not Engine.can(e, via):
            cannot += 1
            out(f"  {Report.yellow('SKIP ')} {rel} {Report.dim('no ' + via + ' command for ' + e.id)}\n")
        else:
            r = Golden.record(corpus, root, via, e, file, timeout=o.timeout)
            if r == Golden.WROTE and fresh:
                made += 1
                out(f"  {Report.cyan('NEW  ')} {rel}\n")
            elif r == Golden.WROTE:
                wrote += 1
                out(f"  {Report.cyan('WROTE')} {rel}\n")
            elif r == Golden.UNCHANGED:
                same += 1
                if o.verbose:
                    out(f"  {Report.dim('same')}  {rel}\n")
            else:
                cannot += 1
                out(f"  {Report.yellow('SKIP ')} {rel} {Report.dim(Engine.status_name(r[1]))}\n")
    out(f"\n{Report.rule()}\n")
    out(f"{Report.bold('regen')}      {wrote} rewritten, {made} newly recorded, "
        f"{same} already current, {cannot} could not be recorded\n")
    out(f"{Report.yellow('review the diff before committing: a golden is the corpus' + chr(39) + 's memory')}\n")
    return 0


def cmd_expect(o: Opts) -> int:
    corpus = load_corpus_cfg(o)
    # A golden is one engine's answer, so unless the caller named engines, the
    # ones to run are the ones that recorded them.  Comparing a second engine
    # against another's golden is the consensus question wearing a disguise.
    #
    # Computed locally and passed down: writing it back into [o] would leak
    # into whatever runs next, and `zyq suite` shares one options record across
    # every step — which is exactly how consensus once found itself with one
    # engine.
    if o.only:
        only = o.only
    else:
        croot = Engine.under(o.corpus)
        only = sorted({b for b in (Corpus.golden_by(corpus, relative_to(croot, f))
                                   for f in zy_files(croot)) if b is not None},
                      key=lambda s: s.encode("utf-8", "surrogateescape"))
    engines = announce_missing(load_engines(o, only=only))
    if not engines:
        die(2, "no installed engine to check goldens against")
    root = corpus_root(o)
    every = select(o, corpus, root)
    files = every if (o.regen and o.regen_new) else [f for f in every if Golden.has_golden(f)]
    if not files:
        die(2, f"no .zy file under {root} has a .expected beside it")

    # How the golden was recorded: `zymbol run` for most of the corpus,
    # `zymbol check` for errors/semantic/.  An engine with no check_cmd is not
    # judged on the second group rather than failing all of it.
    def want_via(rel):
        return o.via if o.via is not None else Corpus.golden_via(corpus, rel)
    if o.regen:
        return cmd_regen(o, corpus, engines, root, files, want_via)
    fail = 0
    for via in ("run", "check"):
        group = [f for f in files if want_via(relative_to(root, f)) == via]
        if not group:
            continue
        able = [e for e in engines if Engine.can(e, via)]
        if not able:
            out(f"\n{Report.yellow('SKIP')}  {len(group)} goldens recorded via `{via}`, "
                f"and no selected engine can {via}\n")
            continue
        out(f"\n{Report.bold('expect')} {len(group)} goldens via `{via}` × {len(able)} engines "
            f"({', '.join(e.id for e in able)})\n")
        t = Report.new_gtally()
        for file in group:
            rel = relative_to(root, file)
            res = Golden.run_one(corpus, root, via, able, file, rel, timeout=o.timeout)
            Report.grecord(t, res)
            Report.print_golden(res, o.verbose)
        Report.print_gsummary(t, len(group), via)
        fail += t.gfail
    return 1 if fail > 0 else 0


# The two classes of rejection, and why the report has to tell them apart.
#
# `// @reject:` is a form the language refuses *today*: an engine that runs it
# is a live bug, and the gate must go red.  `// @reject-pending:` is a form
# already decided and not yet built — the decision exists, the code does not.
# Both belong under `reject/`, because the alternative is keeping the decision
# in somebody's head until the day somebody implements it.
#
# What they cannot share is the exit code.  A red that does not distinguish a
# regression from a backlog item is a red that gets learned and ignored.
#
# The pending marker also has to be able to expire: a `@reject-pending` that
# every engine now refuses is *built*, and leaving it pending would keep a
# backlog entry alive for work already done.  That check needs engine results,
# so it lives here rather than in `audit`; promoting it is a one-word edit, so
# it fails rather than warns.
LIVE, PENDING = "live", "pending"
REJECT_PREFIX = {LIVE: "// @reject:", PENDING: "// @reject-pending:"}


def reject_declaration(file: str):
    """Which class a file declares, and the reasons it gives.  The reason lives
    in the file so the report can quote it instead of keeping a second copy
    that drifts.  `// @reject-pending:` does not start with `// @reject:`, so
    the two never cross-match."""
    lines = read_file(file).split("\n")

    def scan(cls):
        p = REJECT_PREFIX[cls]
        res = []
        for l in lines:
            l = trim(l)
            if len(l) > len(p) and l.startswith(p):
                res.append(trim(l[len(p):]))
        return res
    rs = scan(PENDING)
    if rs:
        return PENDING, rs
    rs = scan(LIVE)
    return (LIVE, rs) if rs else None


def cmd_reject(o: Opts) -> int:
    """Forms every engine must refuse.

    Consensus cannot see these: it compares what programs *print*, and a
    refused program prints nothing.  An engine that quietly accepts
    `m[1][2] = 77` gives the language two ways to write the same change, one of
    which hides the intent — and every stdout-comparing suite passes it."""
    engines = announce_missing(load_engines(o))
    if not engines:
        die(2, "no installed engine to check rejections against")
    root = Engine.under(o.reject_dir)
    files = zy_files(root)
    if not files:
        die(2, f"no .zy files under {root}")
    out(f"{Report.bold('reject')} {len(files)} forms × {len(engines)} engines "
        f"({', '.join(e.id for e in engines)})\n")
    bad = pending = stale = checked = 0
    for file in files:
        rel = relative_to(root, file)
        # A file with no marker at all is reported by `audit`.  Here it counts
        # as live: a rejection nobody wrote a reason for is not a licence to
        # accept the form.
        decl = reject_declaration(file)
        cls, reasons = decl if decl is not None else (LIVE, [])
        results = Engine.run_all(engines, file, timeout=o.timeout)
        # `unsupported` means the engine refused the program, which is the
        # correct answer here.  Only a clean run is a failure.  No engine
        # declares `unsupported` prefixes today; the branch stays because the
        # field is the declared way for a new engine to say "I cannot run
        # this", and a reject suite that mistook that for a pass would be worse
        # than one that never saw it.
        accepted = [r for r in results
                    if r.status == Engine.COMPLETED and Engine.verdict_of(r) == Engine.OK]
        ran = [r for r in results if r.status != Engine.UNAVAILABLE]
        if ran:
            checked += 1

        def quote_why():
            for why in reasons:
                out(f"    {Report.dim('why|')} {why}\n")
        if accepted:
            if cls == LIVE:
                bad += 1
                tag, paint, what = "ACCEPTED", Report.red, "ran it and exited 0; it must be refused"
            else:
                pending += 1
                tag, paint, what = ("PENDING ", Report.yellow,
                                    "ran it and exited 0; declared, not built yet")
            out(f"\n{paint(tag)} {Report.bold(rel)}\n")
            for r in accepted:
                out(f"    {r.eid:<8} {Report.dim(what)}\n")
            quote_why()
        elif cls == PENDING and ran:
            # Refused everywhere while still marked pending: the work is done,
            # and the marker is the only thing left claiming it is not.
            stale += 1
            out(f"\n{Report.red('PROMOTE ')} {Report.bold(rel)}\n")
            out(f"    {Report.dim('every engine refuses it: change @reject-pending: to @reject:')}\n")
            quote_why()
        elif o.verbose:
            out(f"  {Report.green('refused ')} {rel}\n")
    out(f"\n{Report.rule()}\n")
    out(f"{Report.bold('reject')}     {len(files)} forms: "
        f"{Report.green(str(checked - bad - pending))} refused everywhere, "
        f"{(Report.red if bad > 0 else Report.green)(str(bad))} accepted somewhere")
    if pending > 0:
        out(f", {Report.yellow(str(pending))} pending (declared, not built)")
    if stale > 0:
        out(f", {Report.red(str(stale))} to promote")
    out("\n")
    return 1 if bad > 0 or stale > 0 else 0


# ------------------------------------------------------------ script suites

def load_suites(o: Opts) -> list:
    try:
        return Suite.load(Engine.under(o.suites_file))
    except Toml.Error as m:
        die(2, str(m))


def wanted_suites(o: Opts) -> list:
    every = load_suites(o)
    for sid in o.only_suites:
        if not any(s.id == sid for s in every):
            die(2, f"no suite with id '{sid}' in {o.suites_file}")
    return every if not o.only_suites else [s for s in every if s.id in o.only_suites]


def cmd_suites(o: Opts) -> int:
    every = load_suites(o)
    if not every:
        out(f"{Report.dim('no script suites registered')}\n")
        return 0
    out(f"{'id':<8} {'gate':<8} {'state':<10} description\n")
    for s in every:
        gone = Suite.unmet(Engine.under("."), s)
        plain, paint = ("ready", Report.green) if not gone else ("skipped", Report.yellow)
        gate = "yes" if s.gate else Report.dim("no ")
        out(f"{s.id:<8} {gate:<8} {paint(f'{plain:<10}')} {s.desc}\n")
        if gone:
            out(f"         {Report.dim('needs|')} {Report.dim(', '.join(gone))}\n")
    return 0


def cmd_script_suites(o: Opts) -> int:
    """Run the registered script suites.  Their own output goes straight
    through: each has a report that names the file that failed, and swallowing
    it to reprint a tally would lose the only part anybody acts on."""
    root = Engine.under(".")
    worst = 0
    for s in wanted_suites(o):
        out(f"\n{Report.cyan('══')} {Report.bold(s.id)} {Report.dim(s.desc)}\n")
        sys.stdout.flush()
        res = Suite.run(root, s)
        if res == Suite.PASSED:
            continue
        if res[0] == "skipped":
            out(f"  {Report.yellow('SKIPPED')} {Report.dim('needs ' + res[1])}\n")
        else:
            note = f"exit {res[1]}" + ("" if s.gate else " (not a gate)")
            out(f"  {Report.red('FAILED')} {Report.dim(note)}\n")
            if s.gate:
                worst = 1
    return worst


# ---------------------------------------------------------------- the audit

def cmd_audit(o: Opts) -> int:
    """The corpus grades hundreds of files, so the corpus itself has to be
    graded.  Each finding here is something that looks fine and silently
    reduces coverage."""
    corpus = load_corpus_cfg(o)
    root = corpus_root(o)
    files = zy_files(root)
    rels = [relative_to(root, f) for f in files]
    problems = 0

    def note(kind, msg):
        nonlocal problems
        problems += 1
        out(f"  {Report.yellow(kind)} {msg}\n")
    out(f"{Report.bold('audit')} {Report.dim(root)}\n")

    # A rule matching nothing describes a file somebody renamed.  Left
    # unreported it becomes a rule nobody dares delete.
    for r in Corpus.dead_rules(corpus, rels):
        note("dead rule    ", f"`{r.pat}` matches no file in the corpus")

    # A .expected with no .zy is a golden for a program that no longer exists.
    # And one beside a program corpus.toml excuses for EVERY engine is a golden
    # nobody compares: it goes on describing what the file did the day it was
    # last recorded.
    def walk(d):
        if os.path.isdir(d):
            for e in os.listdir(d):
                walk(concat(d, e))
        elif d.endswith(".expected"):
            zy = remove_extension(d) + ".zy"
            if not os.path.exists(zy):
                note("orphan golden", relative_to(root, d))
            elif Corpus.excused_everywhere(corpus, relative_to(root, zy), path=zy) is not None:
                note("dead golden  ", relative_to(root, d) + " — every engine is excused from its program")
    walk(root)

    # Only test material belongs in the corpus: a program, its golden, its
    # input, its key script, and prose about them.  What git CARRIES is read,
    # not what the disk holds: a run's leftovers ignored by .gitignore are this
    # machine's business, and committing them is the defect — an empty file
    # called `25` came in with the initial import.
    material = (".zy", ".expected", ".input", ".keys", ".md")
    try:
        p = subprocess.run(["git", "-C", root, "ls-files", "-z", "--", "."],
                           stdout=subprocess.PIPE, stderr=None)
        if p.returncode == 0:
            for f in p.stdout.decode("utf-8", "surrogateescape").split("\x00"):
                if f != "" and not f.endswith(material):
                    note("not a test   ", f + " — tracked in the corpus, and not test material")
    except OSError:
        pass

    # A rejection with no reason is indistinguishable from a program that
    # happens to fail today.  The check is static, so it belongs here rather
    # than in `reject`; the complementary rule — a `@reject-pending` every
    # engine already refuses — needs results and lives there.
    reject_root = Engine.under(o.reject_dir)
    for f in zy_files(reject_root):
        if reject_declaration(f) is None:
            note("no reason    ", f"{o.reject_dir}/{relative_to(reject_root, f)} — needs "
                                  "`// @reject:` or `// @reject-pending:`")

    # A .zy with no golden is only checked by consensus, which is blind to all
    # engines drifting together.  Informational, not a failure.
    no_golden = [f for f in files if not Golden.has_golden(f)]

    # A golden recorded via `check` that no engine can produce is a golden
    # nobody compares.
    try:
        engines = Engine.load_engines(Engine.under(o.engines_file))
    except Toml.Error:
        engines = []
    if not any(Engine.can(e, "check") for e in engines):
        for rel in rels:
            if Corpus.golden_via(corpus, rel) == "check":
                note("unchecked    ", rel + " — no engine declares a check_cmd")

    # Every file the corpus excuses for *every* engine is a file nothing tests.
    # That may be right, but it should be a short list somebody has read.
    dead_files = [relative_to(root, f) for f in files
                  if Corpus.excused_everywhere(corpus, relative_to(root, f), path=f) is not None]

    out(f"\n{Report.rule()}\n")
    out(f"{Report.bold('corpus')}        {len(files)} .zy · {len(files) - len(no_golden)} with goldens · "
        f"{len(no_golden)} consensus-only · {len(dead_files)} excused for every engine\n")
    if o.verbose:
        for f in no_golden:
            out(f"    {Report.dim('consensus-only|')} {relative_to(root, f)}\n")
        for rel in dead_files:
            out(f"    {Report.dim('excused|')} {rel}\n")
    out(f"{Report.dim('tags')}      {Report.dim(', '.join(Corpus.tags(corpus)))}\n")
    if problems == 0:
        out(f"{Report.green('no hygiene problems')}\n")
        return 0
    out(f"{Report.red('hygiene problems:')} {problems}\n")
    return 1


# ------------------------------------------------------------------- excused

def cmd_excused(o: Opts) -> int:
    """The files corpus.toml excuses, one corpus-relative path per line, for the
    scripts that execute the corpus without going through zyq.  They have to
    honour the same table, and a second TOML reader written in bash would be
    one more list that drifts from this one.

    With `--engines a,b`, the files excused for every one of those engines;
    without it, the files excused for every engine there is."""
    corpus = load_corpus_cfg(o)
    root = corpus_root(o)
    for f in zy_files(root):
        rel = relative_to(root, f)
        if not o.only:
            ex = Corpus.excused_everywhere(corpus, rel, path=f) is not None
        else:
            ex = all(Corpus.excused(corpus, eid, rel, path=f) is not None for eid in o.only)
        if ex:
            out(rel + "\n")
    return 0


# ------------------------------------------------------------------ selftest

def cmd_selftest() -> int:
    """zyq decides whether hundreds of files pass, so zyq has to be checked too
    — against cases whose answer is known by reading them.  This is not
    ceremony: the two harness defects found while producing the first
    consensus numbers both inflated the divergence count and neither was
    visible in the output."""
    fails = total = 0

    def ok(name, cond):
        nonlocal fails, total
        total += 1
        if not cond:
            fails += 1
            out(f"  {Report.red('FAIL')} {name}\n")

    def rx(p, s):
        try:
            return Rx.is_match(Rx.parse(p), s)
        except Rx.Error:
            return False

    # Rx: the shapes the wildcard table and the redactions depend on.
    FLOAT = "-?[0-9]+(\\.[0-9]+)?([eE][+-]?[0-9]+)?"
    TIME = "[0-9]+(\\.[0-9]+)?(ms|µs|us|ns|s)"
    DATE = "[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]"
    ok("int matches", rx("-?[0-9]+", "-42"))
    ok("int rejects float", not rx("-?[0-9]+", "4.2"))
    ok("int rejects empty", not rx("-?[0-9]+", ""))
    ok("float exponent", rx(FLOAT, "1.5e-9"))
    ok("float bare int", rx(FLOAT, "7"))
    ok("num has no exp", not rx("-?[0-9]+(\\.[0-9]+)?", "1e9"))
    ok("time ms", rx(TIME, "12ms"))
    ok("time s", rx(TIME, "0.167s"))
    ok("time µs utf8", rx(TIME, "3µs"))
    ok("time rejects word", not rx(TIME, "fast"))
    ok("date", rx(DATE, "2026-08-11"))
    ok("date rejects short", not rx(DATE, "26-08-11"))
    ok("negated class", rx("[^ \t\r]+", "a/b.zy"))
    ok("negated excludes", not rx("[^ \t\r]+", "a b"))
    ok("alternation", rx("(cat|dog)s", "dogs"))
    ok("optional group", rx("ab?c", "ac"))
    ok("greedy backtracks", rx("[0-9]+2", "1232"))
    # A pattern that could loop for ever if `*` accepted empty repetitions.
    ok("empty rep is safe", rx("(a*)*b", "aaab"))
    # The two places this subset is not Python's `re`, kept on purpose (rx.py).
    ok("first match decides, as before", not rx("a|ab", "ab"))
    ok("a backslash letter is the letter", rx("\\d", "d") and not rx("\\d", "5"))
    ok("an empty repetition is refused", not rx("(a*)+b", "b"))
    ok("a class matches one byte", not rx("a[^x]b", "aµb") and rx("a[^x]+b", "aµb"))

    # Rx: replacement, which is what redaction is built on.
    def repl(p, w, s):
        return Rx.replace_all(Rx.parse(p), w, s)
    ok("redact one", repl('"id": "[0-9a-f-]*"', '"id": "<UUID>"', '{"id": "9f2c-11"}')
       == '{"id": "<UUID>"}')
    ok("redact many", repl("[0-9]+", "N", "a1b22c333") == "aNbNcN")
    ok("redact none", repl("[0-9]+", "N", "abc") == "abc")

    # Globs: `*` must not cross a separator, or an exclusion silently widens.
    g = Corpus.glob_match
    ok("glob star", g("stdlib/*.zy", "stdlib/a.zy"))
    ok("glob star stops", not g("stdlib/*.zy", "stdlib/n/a.zy"))
    ok("glob doublestar", g("stress_v2/**", "stress_v2/a/b.zy"))
    ok("glob exact", g("a/b.zy", "a/b.zy"))
    ok("glob no partial", not g("a/b.zy", "a/b.zyx"))
    ok("glob prefix star", g("stdlib/stdlib_db_*.zy", "stdlib/stdlib_db_tx.zy"))

    # Golden matching: literals stay literal.  A golden line full of brackets
    # is text, and compiling it as a pattern would change what it means.
    c = Corpus.Corpus(wildcards=[
        Corpus.Wildcard("***int***", Rx.parse("-?[0-9]+")),
        Corpus.Wildcard("***time***", Rx.parse(TIME)),
    ])

    def lm(gl, a):
        return Corpus.line_matches(c, gl, a)
    ok("golden literal", lm("hello", "hello"))
    ok("golden literal no", not lm("hello", "hallo"))
    ok("golden brackets", lm("[1, 2, 3]", "[1, 2, 3]"))
    ok("golden pipe", lm("a|b", "a|b"))
    ok("golden star-any", lm("took ****ms", "took 1234ms"))
    ok("golden typed int", lm("n = ***int***", "n = -7"))
    ok("golden typed no", not lm("n = ***int***", "n = seven"))
    ok("golden two markers", lm("***int*** in ***time***", "42 in 0.5s"))
    ok("golden anchored", not lm("n = ***int***", "n = 42 and more"))
    ok("golden greedy give", lm("***int***9", "1239"))
    ok("golden whole out", Corpus.golden_matches(c, "a\n***int***", "a\n5"))
    ok("golden line count", not Corpus.golden_matches(c, "a\nb", "a"))

    # The in-file marker.  It replaced two markers that one runner each could
    # see, so getting its parse wrong silently un-skips or over-skips a corpus
    # that lives in another repository.
    fd, tmp = tempfile.mkstemp(prefix="zyq_marker", suffix=".zy")
    os.close(fd)

    def write(s):
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(s)
    m = Corpus.marker_in
    write("// @zyq-skip: because\n>> 1 ¶\n")
    ok("marker all", m(tmp) == ([], "because"))
    write("// @zyq-skip zyjs,zyvm: browser only\n")
    ok("marker engines", m(tmp) == (["zyjs", "zyvm"], "browser only"))
    # A legacy marker excuses the engine it was about, not every engine.
    write("// @skip-parity: legacy spelling\n")
    ok("marker legacy js", m(tmp) == (["zyjs"], "legacy spelling"))
    write("// @vm-skip\n")
    ok("marker legacy vm", m(tmp) == (["zyvm"], ""))
    write("// @zyq-skip: everybody\n")
    ok("marker zyq is all", m(tmp) == ([], "everybody"))
    write('>> "@zyq-skip: not a comment" ¶\n')
    ok("marker needs //", m(tmp) is None)
    write(">> 1 ¶\n")
    ok("marker absent", m(tmp) is None)
    # A long header must still work: the window is the leading comment block,
    # not a line count.
    write("// a\n// b\n// c\n// d\n// e\n// f\n// g\n// h\n// i\n// j\n"
          "// k\n// l\n// m\n// @zyq-skip: deep in a long header\n>> 1 ¶\n")
    ok("marker long header", m(tmp) == ([], "deep in a long header"))
    # ... and a comment *after* code must not: that is prose about the marker,
    # not a declaration of one.
    write(">> 1 ¶\n// @zyq-skip: this is discussion, not a rule\n")
    ok("marker after code", m(tmp) is None)
    try:
        os.remove(tmp)
    except OSError:
        pass

    # The output filters, reproduced from two shell scripts: get these wrong
    # and every golden fails at once.
    ok("strip warnings", Golden.strip_warnings(
        "out\nwarning: x\n  --> f.zy:1\n   note\n  = help\n\nmore") == "out\nmore")
    ok("strip ansi", Golden.strip_ansi("\x1b[0;31merror\x1b[0m: x") == "error: x")
    ok("chomp", Golden.chomp("a\n\n\n") == "a")

    # Diagnostic normalisation, against stderr captured from the engines
    # (arithmetic/04_comparison_ops.zy, 2026-10-01): the CLI's colour, excerpt
    # and caret, and the browser's bare form, must come out as one text.
    rust = ("\x1b[1m\x1b[31merror\x1b[39m\x1b[0m: '!=' is not a valid Zymbol operator\n"
            "  \x1b[1m\x1b[34m-->\x1b[39m\x1b[0m arithmetic/04_comparison_ops.zy:5:7\n"
            "\x1b[1m\x1b[34m   5\x1b[39m\x1b[0m \x1b[34m|\x1b[39m\n"
            "\x1b[1m\x1b[34m   5\x1b[39m\x1b[0m \x1b[34m|\x1b[39m >> (a != 5) ¶\n"
            "\x1b[34m     |\x1b[39m \x1b[1m\x1b[31m      ^^\x1b[39m\x1b[0m\n"
            "  \x1b[1m\x1b[32m= help:\x1b[39m\x1b[0m use '<>' for not-equal  →  a <> b\n")
    browser = ("error: '!=' is not a valid Zymbol operator\n"
               "  --> arithmetic/04_comparison_ops.zy:5:7\n"
               "  = help: use '<>' for not-equal  →  a <> b\n")
    nd = Compare.normalise_diagnostics
    ok("diag: the CLI's colour and excerpt are presentation", nd(rust) == nd(browser))
    ok("diag: a location keeps its line, not its path or column",
       nd("  --> /tmp/zyq_1/x.zy:12:4") == "--> 12" and nd("  --> line 12") == "--> 12"
       and nd("  --> x.zy:12") == "--> 12")
    ok("diag: an absolute or .zy path is its last component",
       nd("in '/home/u/corpus/m/x.zy'") == "in 'x.zy'" and nd("in 'm/x.zy'") == "in 'x.zy'")
    ok("diag: a module name, an operator and a lone slash are information",
       nd("std/math: `$/` and </ f />") == "std/math: `$/` and </ f />")

    # The separator used to be a value built when the report module was
    # loaded, before `--no-colour` had been read, so it carried a bold escape
    # whatever the flag said.  Asked with colour off, it must not contain one.
    colour = Report.use_colour
    Report.use_colour = False
    ok("report: the separator honours --no-colour", "\x1b" not in Report.rule())
    Report.use_colour = colour

    # Exit status is the contract: an unexpected exception inside zyq must
    # read as "could not run" (2), never as "a real failure" (1).
    ok("a crash exits 2", _crash_code() == 2)

    out(f"{Report.bold('selftest')}   {total} checks, "
        f"{Report.green('all passed') if fails == 0 else Report.red(str(fails) + ' failed')}\n")
    return 1 if fails > 0 else 0


def _crash_code() -> int:
    def boom(_o):
        raise RuntimeError("selftest: a deliberate crash")
    saved = sys.stderr
    try:
        sys.stderr = open(os.devnull, "w")
        return _guarded(lambda: boom(None))
    finally:
        sys.stderr.close()
        sys.stderr = saved


# ------------------------------------------------------------------- suite

def cmd_suite(o: Opts) -> int:
    """One command, one verdict.  This is what every other repository's test
    script delegates to, so it must never report success for something it
    skipped."""
    # `--only` names script suites, so asking for one means asking for that and
    # nothing else: a CI runner that owns the benchmark baseline wants
    # `zyq suite --only bench`, not the whole corpus swept again first.
    if o.only_suites:
        return cmd_script_suites(o)

    # A step that cannot run at all (`die`) ends the whole run with its code,
    # as it always has: the summary below only ever reports steps that ran.
    def step(name, f):
        out(f"\n{Report.cyan('══')} {Report.bold(name)}\n")
        sys.stdout.flush()
        return (name, f())

    def consensus():
        # The gate audits its own exclusions: only the excused engines are
        # started, and only on the files that excuse them, for the one failure
        # `audit` structurally cannot see — a rule that was true when it was
        # written and has quietly stopped being.
        o.audit_exclusions = True
        return cmd_consensus(o)
    results = [
        step("selftest", cmd_selftest),
        step("audit", lambda: cmd_audit(o)),
        step("reject", lambda: cmd_reject(o)),
        step("expect", lambda: cmd_expect(o)),
        step("consensus", consensus),
        # The script suites last: they are the slowest, and by the time they
        # run the differential answers are already on screen.
        ("suites", cmd_script_suites(o)),
    ]
    out(f"\n{Report.rule()}\n")
    out(f"{Report.bold('zyq suite')}\n")
    for name, code in results:
        verdict = (Report.green("pass") if code == 0 else Report.red("FAIL") if code == 1
                   else Report.yellow("could not run"))
        out(f"  {name:<10} {verdict}\n")
    worst = max(code for _, code in results)
    out(f"{Report.green('all gates pass') if worst == 0 else Report.red('the gate is red')}\n")
    return worst


# --------------------------------------------------------------------- main

def _guarded(f) -> int:
    """Run [f] and turn every way it can end into an exit status.  An
    exception nobody expected is a defect in zyq, not in the language: it is
    printed, and it exits 2 — never 1, which would read as a real failure."""
    try:
        r = f()
        return 0 if r is None else r
    except Exit as e:
        return e.code
    except KeyboardInterrupt:
        return 130
    except BrokenPipeError:
        return 0
    except Exception:
        sys.stdout.flush()
        sys.stderr.write("zyq: internal error — this is a defect in zyq, not in the language\n")
        traceback.print_exc()
        return 2


def main(argv: list, launcher: str) -> int:
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8", errors="surrogateescape")
    Engine.launcher_dir = os.path.dirname(os.path.realpath(launcher))

    def run():
        Engine.set_root(resolve_root(argv))
        args = strip_root(argv)
        if not args:
            usage(2)
        cmd, rest = args[0], args[1:]
        if cmd in ("-v", "--version"):
            out(f"zyq {VERSION}\n")
            return 0
        commands = {
            "engines": cmd_engines, "suites": cmd_suites, "consensus": cmd_consensus,
            "expect": cmd_expect, "reject": cmd_reject, "audit": cmd_audit,
            "excused": cmd_excused, "suite": cmd_suite,
        }
        if cmd in commands:
            return commands[cmd](parse_args(rest))
        if cmd == "selftest":
            parse_args(rest)
            return cmd_selftest()
        if cmd == "show":
            if not rest:
                die(2, "show needs a file")
            return cmd_show(parse_args(rest[1:]), rest[0])
        err_out(f"zyq: unknown command: {cmd}\n")
        usage(2)
    code = _guarded(run)
    try:
        sys.stdout.flush()
    except BrokenPipeError:
        pass
    return code
