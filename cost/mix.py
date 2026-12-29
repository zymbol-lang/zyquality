#!/usr/bin/env python3
"""Two operations that are cheap alone are cheap together: every pair, everywhere.

`sweep.py` is a list, and a list has the cells somebody wrote. It had
`x[1>i]$~ v` with an array inside `x` and not with a text, and that copied the
text whole on every turn. Here nothing is listed but the parts: an operation
(`ATOMS`), where in `x` the collection it works on lives (`HOMES`), and where in
the program `x` lives (`PLACES`). The rest is their product.

What is right needs no table either:

* an operation alone, asked for N turns over a collection of 3 N, does work that
  grows with N and not with N x N — or it is in `HEAVY`, with the reason;
* any two operations that are, one after the other in the same turn, are too.
  Nearly every quadratic cost this project has had was a pair: something read,
  and still held when the next thing was edited.

Work is counted (`--count`), never timed. Programs are asked in bundles, since
work only adds: a bundle that grows with N holds no cell that does not. One that
fails is taken apart.

The answers are compared too, and each cell answers with all it read.

    mix.py                      what the gate runs
    mix.py --all                the whole product: some minutes
    mix.py --walks              what no counter sees, in processor instructions
    mix.py --clock              the browser's engines, which count nothing
    mix.py --answers            the answers alone, in the four engines
    mix.py --random 2000        sequences of 3 to 5 operations; --seed to repeat one
    mix.py --only 'text .*set'  --show    print the programs

Exit 0 when every rule holds, 1 when one does not, 2 when nothing could be asked.
"""

import argparse
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import sweep
from run import COUNTING, ENGINES, ZYMBOL
from sweep import Refused

# ── The parts ────────────────────────────────────────────────────────────────
#
# In an atom: P is the collection, P[e] one of its elements however deep it
# lies, `P := v` gives it a new value, J is this operation's own number — two in
# one turn never get the same one — and h is where what is read adds up.
#
# "edit" writes P. "hold" leaves another variable holding P, so an edit after it
# copies by right: `y = x` followed by a write to `x` is what a value means.
# "alone" is an operation in `HEAVY`.

ARRAY = {
    "el": ("", "h = h + P[J]"),
    "last": ("", "h = h + P[-1]"),
    "len": ("", "h = h + P$#"),
    "slice": ("", "z = P$[J..J]\nh = h + z[1]"),
    "has": ("", "? P$? 1 { h++ }"),
    "eq": ("", "? P == [2] { h++ }"),
    "arg": ("", "h = h + first(P)"),
    "lambda": ("", "g = a -> a[1]\nh = h + g(P)"),
    "pipe": ("", "h = h + (P |> first)"),
    "match": ("", "?? P[1] { 1 => { h++ }\n _ => { h = h + 2 } }"),
    "walk one": ("", "@ v:P { h = h + v\n @! }"),
    "text of el": ("", 's = "{h}" P[J]\nh = h + s$#'),
    "pair": ("", "(p, q) = (P[J], P$#)\nh = h + p + q"),
    "caught": ("", "!? { h = h + P[0] } :! { h++ }"),
    "caught in f": ("", "!? { h = h + bad(P) } :! { h++ }"),
    "caught in loop": ("", "!? { @ v:P { h = h + v + P[0] } } :! { h++ }"),
    "caught, finally": ("", "!? { h = h + P[0] } :! { !? { h = h + P[0] } :! { h++ } } :> { h = h + P[1] }"),
    "caught edit": ("edit", "!? { P$+ (1 /! (h - h)) } :! { h++ }"),
    "caught set": ("edit", "!? { P[0]$~ J } :! { h++ }"),
    "caught pop": ("edit", "!? { P$-[90000000] } :! { h++ }"),
    "walk to first": ("", "z = 0\n@ v:P { z = v\n @! }\nh = h + z"),
    "hold": ("hold", "y = P\nh = h + y[1]"),
    "push": ("edit", "P$+ J"),
    "build": ("edit", "P := P$+ J"),
    "push two": ("edit", "P$++ J J"),
    "build two": ("edit", "P := P$+ J$+ J"),
    "set": ("edit", "P[J]$~ J"),
    "set self": ("edit", "P[J]$~ (P[J] + 0)"),
    "set last": ("edit", "P[-1]$~ (P[1] + J)"),
    "push read": ("edit", "P$+ (P[-1] + 1)"),
    "swap": ("edit", "t = P[J]\nP[J]$~ P[-1]\nP[-1]$~ t"),
    "pop": ("edit", "P$-[-1]"),
    "if set": ("edit", "? P[J] > 0 { P[J]$~ J }"),
    "slice n": ("", "z = P$[J:1]\nh = h + z[1]"),
    "pop run": ("edit", "P$-[P$#..P$#]"),
    "pop n": ("edit", "P$-[P$#:1]"),
    "insert last": ("edit", "P$+[P$#] J"),
    "over": ("edit", "P[J]$~ (P[J] * 2 % 7)"),
}
TEXT = {
    "el": ("", "? P[J] == A { h++ }"),
    "last": ("", "? P[-1] == A { h++ }"),
    "len": ("", "h = h + P$#"),
    "slice": ("", "z = P$[J..J]\n? z == S { h++ }"),
    "has": ("", "? P$? A { h++ }"),
    "eq": ("", '? P == "q" { h++ }'),
    "arg": ("", "? first(P) == A { h++ }"),
    "lambda": ("", "g = a -> a[1]\n? g(P) == A { h++ }"),
    "walk one": ("", "@ c:P { ? c == A { h++ }\n @! }"),
    "text of el": ("", 's = "{h}" P[J]\nh = h + s$#'),
    "hold": ("hold", "y = P\n? y[1] == A { h++ }"),
    "push": ("edit", "P$+ A"),
    "join": ("edit", 'P := P "b"'),
    "join n": ("edit", "P := P J"),
    "build": ("edit", 'P$++ "b" J'),
    "interp": ("edit", 'P := "{P}b"'),
    "set": ("edit", "P[J]$~ B"),
    "set self": ("edit", "P[J]$~ P[1]"),
    "slice n": ("", "z = P$[J:1]\n? z == S { h++ }"),
    "pop run": ("edit", "P$-[P$#..P$#]"),
    "pop n": ("edit", "P$-[P$#:1]"),
    "insert last": ("edit", "P$+[P$# + 1] A"),
    "caught": ("", "!? { ? P[0] == A { h++ } } :! { h++ }"),
    "caught set": ("edit", "!? { P[0]$~ B } :! { h++ }"),
    "caught edit": ("edit", "!? { P$+ J } :! { h++ }"),
    "caught pop": ("edit", "!? { P$-[90000000] } :! { h++ }"),
    "set wider": ("alone", "P[J]$~ W"),
    "pop": ("edit", "P$-[-1]"),
}
DICT = {
    "get": ("", 'h = h + P["k{J}"]'),
    "len": ("", "h = h + P$#"),
    "has": ("", '? P$? "k1" { h++ }'),
    "has not": ("", '? P$? "z{J}" { h++ }'),
    "eq": ("", "? P == #(z: 1) { h++ }"),
    "arg": ("", "h = h + key(P)"),
    "walk one": ("", "@ q:P { h = h + q$#\n @! }"),
    "walk one pair": ("", "@ (q, v):P { h = h + v\n @! }"),
    "caught": ("", '!? { h = h + P["z"] } :! ##Key { h++ }'),
    "caught set": ("edit", '!? { P["k1"]$~ (1 /! (h - h)) } :! { h++ }'),
    "caught forget": ("edit", '!? { P$-["z"] } :! { h++ }'),
    "hold": ("hold", "y = P\nh = h + y.k1"),
    "set": ("edit", 'P["k{J}"]$~ J'),
    "set self": ("edit", 'P["k{J}"]$~ (P["k{J}"] + 1)'),
    "add": ("edit", 'P["n{J}"]$~ J'),
    "forget": ("edit", 'P$-["d{J}"]'),
    "forget oldest": ("edit", 'z = ""\n@ q:P { z = q\n @! }\nP$-[z]\nP["o{J}"]$~ J'),
    "forget newest": ("edit", 'P["m{J}"]$~ 1\nP$-["m{J}"]'),
}
KINDS = {
    "array": (ARRAY, "mk(SIZE)", {}),
    "text": (TEXT, "'a'$* (SIZE)", {"A": "'a'", "B": "'c'", "S": '"a"', "W": "'é'"}),
    "é": (TEXT, "'é'$* (SIZE)", {"A": "'é'", "B": "'ñ'", "S": '"é"', "W": "'a'"}),
    "dict": (DICT, "sessions(SIZE)", {}),
}

# Where the collection lives in x: how x starts, P, P[e] and `P := v`.
HOMES = {
    "x": ("{T}", "x", "x[{e}]", "x = {v}"),
    "x[1]": ("[{T}, {T}]", "x[1]", "x[1>{e}]", "x[1]$~ ({v})"),
    "x.a": ("#(n: 0, a: {T})", "x.a", "x.a[{e}]", "x.a$~ ({v})"),
    'x["a"]': ("#(n: 0, a: {T})", 'x["a"]', 'x["a">{e}]', 'x["a"]$~ ({v})'),
    'x["b">2]': ("#(n: 0, b: [{T}, {T}])", 'x["b">2]', 'x["b">2>{e}]', 'x["b">2]$~ ({v})'),
}

HELP = sweep.HELP + """sessions(n) { d = #()
 @ i:1..n { d["k{i}"]$~ i
 d["d{i}"]$~ i }
 <~ d }
bad(a) { <~ a[0] }
"""

# Not cheap alone, and why: (cell, reason). Every other atom has to be.
HEAVY = [
    (r"(text|é) set wider .*", "a character of another width moves the rest of the text, which is UTF-8"),
]
# The same, for `--walks` and `--clock`, which see more than copies. The engine is part of the name.
WALKING = [
    (r"dict forget at .* zyjs", "ZYJS-087, open: the keys are a list, and the shorter side of it moves"),
]
# Cheap alone and dear together, and why.
KNOWN = []


def element(kind_home, e):
    """`P[e]`: one step more, and a step that is not a name or a number goes in parentheses."""
    if ">" in kind_home and not re.fullmatch(r"-?\w+", e):
        e = f"({e})"
    return kind_home.replace("{e}", e)


def turn(atom, home, own, words):
    """An atom, written for the place its collection lives in."""
    _, whole, one, give = HOMES[home]
    text = re.sub(r"\bJ\b", own, atom)
    text = re.sub(r"\bP := (.*)", lambda m: give.replace("{v}", m[1]), text)
    text = re.sub(r"\bP\[((?:\"[^\"]*\"|[^\]\"])*)\]", lambda m: element(one, m[1]), text)
    text = re.sub(r"\bP\b", lambda _: whole, text)
    for word, value in words.items():
        text = re.sub(rf"\b{word}\b", lambda _: value, text)
    return text


# ── Where x lives ────────────────────────────────────────────────────────────
#
# Each gives the lines for main.zy and for m.zy; `k` keeps the cells of a bundle
# apart. A cell ends by saying all it read, and what is left of x.

def loop(body):
    return f"@ i:1..N {{ {body} }}"


def top(k, start, body, end):
    return f"x = {start}\nh = 0\n{loop(body)}\n>> h \" \" {end} ¶", ""


def function(k, start, body, end):
    return f"go{k}() {{ x = {start}\nh = 0\n{loop(body)}\n<~ \"{{h}} \" {end} }}\n>> go{k}() ¶", ""


def by_reference(k, start, body, end):
    return (f"step{k}(x<~, h<~, i) {{ {body} }}\nx = {start}\nh = 0\n"
            f"@ i:1..N {{ step{k}(x<~, h<~, i) }}\n>> h \" \" {end} ¶"), ""


def module(k, start, body, end):
    # The state of a module is one `x` for all: each cell starts it again.
    return (f"m::init{k}()\n@ i:1..N {{ m::step{k}(i) }}\n>> m::end{k}() ¶",
            f"init{k}() {{ x = {start}\nh = 0 }}\nstep{k}(i) {{ {body} }}\nend{k}() {{ <~ \"{{h}} \" {end} }}")


def module_loop(k, start, body, end):
    return f">> m::go{k}() ¶", f"go{k}() {{ x = {start}\nh = 0\n{loop(body)}\n<~ \"{{h}} \" {end} }}"


def in_lambda(k, start, body, end):
    return f"g{k} = n -> {{ x = {start}\nh = 0\n{loop(body)}\n<~ \"{{h}} \" {end} }}\n>> g{k}(N) ¶", ""


def in_try(k, start, body, end):
    return f"x = {start}\nh = 0\n@ i:1..N {{ !? {{ {body} }} :! {{ >> _err ¶ }} }}\n>> h \" \" {end} ¶", ""


PLACES = {"top": top, "function": function, "<~": by_reference, "module": module,
          "module loop": module_loop, "lambda": in_lambda, "try": in_try}


class Cell:
    def __init__(self, kind, home, place, names):
        self.kind, self.home, self.place, self.names = kind, home, place, names
        self.name = f"{kind} {', '.join(names)} at {home} @{place}"
        # Three parts, one for each index; each `pop` in a long turn takes one more.
        self.size = "3 * N" if len(names) < 3 else "8 * N"

    def parts(self, k):
        atoms, start, words = KINDS[self.kind]
        body = "\n".join(turn(atoms[a][1], self.home, "ijk"[j % 3], words) for j, a in enumerate(self.names))
        if len(self.names) > 1:
            body = "j = i + N\nk = i + 2 * N\n" * (len(self.names) > 2) + "j = i + N\n" * (len(self.names) == 2) + body
        first, whole, _, _ = HOMES[self.home]
        return PLACES[self.place](k, first.replace("{T}", start.replace("SIZE", self.size)), body, f"{whole}$#")


def program(cells):
    mains, mods = zip(*(c.parts(k) for k, c in enumerate(cells)))
    mods = [m for m in mods if m]
    if not mods:
        return {"main.zy": HELP + "\n".join(mains) + "\n"}
    out = sorted({n for m in mods for n in re.findall(r"^(\w+)\(", m, re.M)})
    text = f"# m {{\n#> {{ {', '.join(out)} }}\nx = 0\nh = 0\n{HELP}" + "\n".join(mods) + "\n}\n"
    return {"m.zy": text, "main.zy": "<# ./m => m\n" + "\n".join(mains) + "\n"}


# ── Asking ───────────────────────────────────────────────────────────────────

N = 400
# The part of the work that goes with N x N, of the N x 3 N there would be if
# every turn touched the whole collection once. A buffer that doubles as it grows
# leaves a few hundredths.
SQUARE = 0.2
EMPTY = {}


def square(engine, cells):
    files = program(cells)
    out, a = sweep.ask(engine, files, N, True)
    _, b = sweep.ask(engine, files, 4 * N, True)
    # Without what an empty program costs, a = L + Q and b = 4 L + 16 Q.
    if engine not in EMPTY:
        EMPTY[engine] = sweep.ask(engine, {"main.zy": ">> 1 ¶\n"}, 1, True)[1]
    c = EMPTY[engine]
    return out, {k: (b[k] - 4 * a[k] + 3 * c[k]) / 12 / (3 * N * N) for k in ("steps", "bytes", "copied")}


def over(q):
    return {k: v for k, v in q.items() if v > SQUARE}


def judge(job):
    """What is wrong in a bundle: [(cell, what)]."""
    engine, cells = job
    try:
        _, q = square(engine, cells)
    except Refused as e:
        if len(cells) == 1:
            return [(cells[0], engine, f"refused: {e}")]
    except subprocess.TimeoutExpired:
        if len(cells) == 1:
            return [(cells[0], engine, "does not end")]
    else:
        if not over(q):
            return []
        if len(cells) == 1:
            return [(cells[0], engine, " ".join(f"{k} {v:.1f} N²" for k, v in over(q).items()))]
    half = len(cells) // 2
    return judge((engine, cells[:half])) + judge((engine, cells[half:]))


def answers(job):
    """The cells of a bundle two engines answer differently."""
    engines, cells = job
    files, got = program(cells), {}
    for e in engines:
        try:
            got[e] = sweep.ask(e, files, 12)[0].splitlines()
        except (Refused, subprocess.TimeoutExpired) as x:
            got[e] = [f"refused: {x}"]
    if len({tuple(v) for v in got.values()}) == 1 and not got[engines[0]][:1] == ["refused"]:
        return []
    if len(cells) == 1:
        return [(cells[0], "", " | ".join(f"{e}: {' '.join(v)[:60]}" for e, v in got.items()))]
    half = len(cells) // 2
    return answers((engines, cells[:half])) + answers((engines, cells[half:]))


# `--count` does not see a walk that copies nothing: `t$-[i:n]` counted all the
# characters of `t` each time. So one operation is run over a small collection
# and over a large one, and the processor's instructions are counted, which
# valgrind does the same on every machine. TURNS more turns have to cost the
# same on both.
SMALL, TURNS = 1000, 150
LARGE = {"array": 8000, "dict": 8000, "text": 64000, "é": 64000}      # a text is cheap to make, and to walk
WALK = 1000         # instructions a turn: far under what walking the difference takes


def instructions(engine, cells, size, turns):
    for c in cells:
        c.size = str(size)
    with tempfile.TemporaryDirectory(prefix="mix-") as d:
        where = Path(d)
        sweep.write(where, program(cells), turns)
        r = subprocess.run(["valgrind", "--tool=cachegrind", "--cache-sim=no", "--cachegrind-out-file=/dev/null"]
                           + ENGINES[engine](where / "main.zy"), cwd=where, capture_output=True, text=True,
                           stdin=subprocess.DEVNULL, timeout=sweep.PATIENCE)
    if r.returncode != 0 or "rror" in r.stdout[:200]:
        raise Refused(next((x for x in (r.stdout + r.stderr).splitlines() if "rror" in x), f"exit {r.returncode}")[:150])
    return int(re.search(r"I\s+refs:\s+([\d,]+)", r.stderr)[1].replace(",", ""))


def walks(job):
    engine, cells = job
    sizes = (SMALL, LARGE[cells[0].kind])
    try:
        a, b = ((instructions(engine, cells, s, 2 * TURNS) - instructions(engine, cells, s, TURNS)) // TURNS for s in sizes)
    except Refused as e:
        if len(cells) == 1:
            return [(cells[0], engine, f"refused: {e}")]
    else:
        if b - a <= WALK:
            return []
        if len(cells) == 1:
            return [(cells[0], engine, f"{a} instructions a turn over {sizes[0]}, {b} over {sizes[1]}")]
    half = len(cells) // 2
    return walks((engine, cells[:half])) + walks((engine, cells[half:]))


def bundles(cells, size):
    """Cells of one kind, home and place together: a program is about one thing."""
    by = {}
    for c in cells:
        by.setdefault((c.kind, c.home, c.place), []).append(c)
    return [group[i:i + size] for group in by.values() for i in range(0, len(group), size)]


def together(kind, names):
    """Whether these may share a turn: nothing is edited while something holds it."""
    does = {KINDS[kind][0][n][0] for n in names}
    if "forget oldest" in names and {"get", "has", "arg", "hold", "set self", "forget"} & set(names):
        return False    # those need a key that the other takes
    return "alone" not in does and not {"hold", "edit"} <= does


def exists(kind, home, names):
    """A path has no place inside `"{…}"`: only a name does."""
    return home == "x" or not any("{P" in KINDS[kind][0][n][1] for n in names)


def why(table, name):
    return next((reason for pattern, reason in table if re.fullmatch(pattern, name)), None)


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--all", action="store_true", help="every home in every place, not each home in two and each place with one")
    p.add_argument("--only", default="", help="cells whose name matches this pattern")
    p.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) // (1 if os.environ.get("CI") else 2)))
    p.add_argument("--random", type=int, default=0, metavar="M", help="M sequences of 3 to 5 operations instead of the pairs")
    p.add_argument("--seed", type=int, default=None)
    p.add_argument("--answers", action="store_true", help="the answers alone, small, in the four engines")
    p.add_argument("--walks", action="store_true", help="each operation over a small and a large collection, in processor instructions (valgrind)")
    p.add_argument("--clock", action="store_true", help="each operation alone, timed: the browser's engines, which count nothing")
    p.add_argument("--engines", default=None)
    p.add_argument("--bundle", type=int, default=None)
    p.add_argument("--show", action="store_true", help="print the programs instead of asking them")
    a = p.parse_args()

    a.bundle = a.bundle or (96 if a.answers else 24)
    where = [(k, h, pl) for k in KINDS for h in HOMES for pl in PLACES
             if a.all or a.random or h == "x" or pl in ("top", "module")]
    alone = [Cell(k, h, pl, [n]) for k, h, pl in where for n in KINDS[k][0] if exists(k, h, [n])]
    if a.random:
        seed = a.seed if a.seed is not None else random.randrange(10**6)
        print(f"seed {seed}")
        rnd, more = random.Random(seed), []
        while len(more) < a.random:
            k, h, pl = rnd.choice(where)
            names = rnd.choices(list(KINDS[k][0]), k=rnd.randint(3, 5))
            # Each number belongs to one operation, and a key is forgotten once.
            if together(k, names) and exists(k, h, names) and names.count("forget") < 2 and names[3:].count("forget") == 0:
                more.append(Cell(k, h, pl, names))
    else:
        more = [Cell(k, h, pl, [m, n]) for k, h, pl in where for m in KINDS[k][0] for n in KINDS[k][0]
                if together(k, [m, n]) and exists(k, h, [m, n])]
    alone, more = ([c for c in cs if re.search(a.only, c.name)] for cs in (alone, more))
    if a.show:
        for c in alone + more:
            print(f"// ── {c.name}")
            for f, text in program([c]).items():
                print(f"// {f}\n{text.replace(HELP, '')}")
        return 0

    if a.clock:
        a.engines, a.jobs = a.engines or "zyjs,zyjsvm", min(a.jobs, 5)
    if a.walks and not shutil.which("valgrind"):
        print("valgrind is not installed: nothing asked")
        return 2
    if a.walks or a.clock:
        # A walk is in the operation, whatever holds the collection; a copy is not.
        homes = ("x", 'x["b">2]')[:2 if a.clock or a.all else 1]
        alone, more = [c for c in alone if c.home in homes and c.place == "top"], []
    start = time.monotonic()
    engines = a.engines.split(",") if a.engines else list(ENGINES) if a.answers else [e for e in ENGINES if e in COUNTING]
    print(f"{len(alone)} operations and {len(more)} {'sequences' if a.random else 'pairs'}, "
          f"{'/'.join(engines)}, {a.jobs} at once ({ZYMBOL})")
    wrong, explained = [], 0
    with ThreadPoolExecutor(a.jobs) as pool:
        def ask(cells, size):
            if a.answers:
                return [x for r in pool.map(answers, [(engines, b) for b in bundles(cells, size)]) for x in r]
            return [x for r in pool.map(judge, [(e, b) for b in bundles(cells, size) for e in engines]) for x in r]
        if a.clock:
            idle = {e: min(sweep.ask(e, {"main.zy": ">> 1 ¶\n"}, 1)[1] for _ in range(5)) for e in engines}
            for e in engines:
                if reason := sweep.blind(e, idle[e]):
                    print(f"NO VERDICT: the clock of {e} is not to be believed: {reason}")
                    return 2
            asked = [(c, e) for c in alone for e in engines]
            rows = pool.map(sweep.one, [(c.name, program([c]), e, idle[e]) for c, e in asked])
            first = [(c, e, f"refused: {r['no']}" if r["no"] else f"×{r['over']['clock']:.1f} for ×4 turns, from {r['n']}")
                     for (c, e), r in zip(asked, rows) if r["over"] or r["no"]]
        elif a.walks:
            first = [w for r in pool.map(walks, [(e, b) for b in bundles(alone, 16) for e in engines]) for w in r]
        else:
            first = ask(alone, a.bundle)
        dear = {(c.kind, c.home, c.place, c.names[0]) for c, _, _ in first}
        # Only what is cheap alone has to be cheap together.
        rest = [c for c in more if not any((c.kind, c.home, c.place, n) in dear for n in c.names)]
        second = ask(rest, a.bundle)
    for table, found in ((HEAVY + WALKING * (a.walks or a.clock), first), (KNOWN, second)):
        for c, e, what in found:
            if reason := why(table, f"{c.name} {e}"):
                explained += 1
            else:
                wrong.append(f"  {c.name:<58} {e:<6} {what}")
    print("\n".join(wrong))
    asked = len(alone) + len(rest)
    print(f"\n{asked} cells in {time.monotonic() - start:.0f} s: {len(wrong)} wrong, {explained} explained"
          + (f", {len(more) - len(rest)} pairs not asked, one of the two being wrong alone" if len(more) > len(rest) else ""))
    return 2 if not asked else 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
