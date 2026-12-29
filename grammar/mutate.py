#!/usr/bin/env python3
"""Do the two parsers accept the same programs?

    ./mutate.py                        # the gate: a fixed seed, every bucket that is not declared fails
    ./mutate.py --count 40000 --seed 9 # look further
    ./mutate.py --show 3               # programs per bucket
    ./mutate.py --marks                # every one and two punctuation marks in a row, in each kind of place
    ./mutate.py --words                # the first error's words and place too, not only the verdict

The corpus asks whether the engines agree about programs that are right, and
`reject/` about the wrong ones somebody thought of. A form that ONE parser takes
and the other refuses is in neither: `v |> f(_)#?` ran in the browser and nowhere
else, and nothing asked (GLB-188). Here the wrong programs are made rather than
thought of: a corpus program with one token taken out, put in, doubled, swapped
or changed for another, and the question is `zymbol check`'s against the browser's
checker.
"""

import argparse
import collections
import concurrent.futures
import json
import os
import pathlib
import random
import re
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
CORPUS = HERE.parent / "corpus"
ZYMBOL = os.environ.get("ZYMBOL_BIN", "zymbol")
JOBS = min(12, os.cpu_count() or 4)

TOKEN = re.compile(r'''//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|0[xbod]\w+|\d+(?:\.\d+)?|[^\W\d]\w*'''
                   r'''|\$\+\+|\$--|\$\?\?|\$~~|\$!!|\$\^[+-]|\$[-+]\[|\$[-#+~?/*\[><|^!]|\?\?|#\([^\s\w]|#[01?]|##[_.#!'"\[(]?'''
                   r'''|\|>|->|<~|=>|::|\.\.|&&|\|\||==|<>|<=|>=|>>|<<|\+\+|--|\+=|-=|\*=|/=|%=|\^=|@!|@>|!\?|:!|:>|°|¶|\n|[^\s\w]''',
                   re.S)
WORDS = ["x", "1", "0", "1.5", '"a"', "'c'", "#1", "_", "##_", "(", ")", "[", "]", "{", "}", "#(", ",", ";", ":",
         ".", "::", "..", "=", "==", "<>", "<", ">", "<=", ">=", "+", "-", "*", "/", "/!", "%", "^", "!", "&&", "||",
         "|>", "->", "<~", "=>", "~", "°", "?", "??", "_?", "@", "@!", "@>", "!?", ":!", ":>", ">>", "<<", "¶",
         "#?", "$#", "$+", "$-", "$--", "$?", "$??", "$~", "$~~", "$/", "$*", "$[", "$>", "$|", "$<", "$^+", "$^",
         "$!", "$!!", "$+[", "$-[", "$++", "+=", "++", "|", "#|", "\n", "f(x)", "(x -> x)", "x$#", "a[1]", "d.k", "[1, 2]", "(1, 2)"]

# A difference that is known and has somewhere to be read about: a pattern over the
# bucket's line, and why. The gate fails on an entry that no longer matches anything.
KNOWN = []


def seeds():
    """Small programs of the corpus that stand alone: an import is another file's answer."""
    out = []
    for p in sorted(CORPUS.rglob("*.zy")):
        text = p.read_text(encoding="utf-8")
        if len(text) < 2500 and "<#" not in text and "</" not in text and "#> {" not in text:
            out.append((p.relative_to(CORPUS).as_posix(), text))
    return out


def mutant(rnd, text):
    toks = [(m.start(), m.end()) for m in TOKEN.finditer(text)
            if not m.group().startswith(("//", "/*"))]
    if len(toks) < 3:
        return None
    i = rnd.randrange(len(toks) - 1)
    a, b = toks[i]
    how = rnd.choice("drirsic")
    if how == "d":
        new = text[:a] + text[b:]
    elif how == "c":
        new = text[:b] + " " + text[a:b] + text[b:]
    elif how == "r":
        new = text[:a] + rnd.choice(WORDS) + text[b:]
    elif how == "i":
        new = text[:b] + rnd.choice([" ", ""]) + rnd.choice(WORDS) + rnd.choice([" ", ""]) + text[b:]
    else:
        c, d = toks[i + 1]
        new = text[:a] + text[c:d] + text[b:c] + text[a:b] + text[d:]
    return new


def mutants(pool, count, seed):
    """`count` programs, more or less. Each file draws from its own numbers, so one
    added to the corpus brings its programs and changes nobody else's."""
    out, seen = [], set()
    for k, (name, text) in enumerate(pool):
        rnd = random.Random(f"{seed}/{name}")
        for _ in range(count // len(pool) + (k < count % len(pool))):
            new = mutant(rnd, text)
            if new and new not in seen:
                seen.add(new)
                out.append((name, new))
    return out


# Where a run of marks can stand: between two values, before one, after one, at
# the start of a statement, in a pattern, in a parameter list, in a string.
PLACES = ["a = 3\nx = a {} 4\n>> x\n", "a = 3\nx = {}a\n>> x\n", "a = [1]\nx = a{}\n>> x\n", "a = 3\n{} a\n",
          "x = ?? 1 { {}1 => 2\n _ => 3 }\n>> x\n", "f(a{}) { <~ 1 }\n>> f(1)\n"]
MARKS = "!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~°¶" + "§€¬·¿«»→×÷√∞😀\u00a0\u2028\u200b\u0301\u0000\u007f"


def marks():
    runs = [a for a in MARKS] + [a + b for a in MARKS[:34] for b in MARKS[:34]]
    return [(f"place {n + 1}", p.replace("{}", r, 1)) for r in runs for n, p in enumerate(PLACES)]


def rust(src, d, n):
    f = os.path.join(d, f"{n}.zy")
    with open(f, "w", encoding="utf-8") as h:
        h.write(src)
    try:
        r = subprocess.run([ZYMBOL, "check", f], capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return [["crash", "timeout", None, None, None]]
    finally:
        os.unlink(f)
    lines = re.sub(r"\x1b\[[0-9;]*m", "", r.stdout + r.stderr).split("\n")
    out = []
    for i, l in enumerate(lines):
        m = re.match(r"(error|warning): (.*)", l)
        if m:
            at = re.search(r"--> .*?:(\d+):(\d+)", lines[i + 1] if i + 1 < len(lines) else "")
            helps = None
            for k in lines[i + 1:]:
                if re.match(r"(error|warning): ", k):
                    break
                h = re.match(r"\s*= help: (.*)", k)
                if h:
                    helps = h.group(1)
                    break
            out.append([m.group(1), m.group(2), int(at[1]) if at else None, int(at[2]) if at else None, helps])
    if r.returncode not in (0, 1):
        out.append(["crash", f"exit {r.returncode}", None, None, None])
    return out


def shape(msg):
    """The message without the program's own names and values, so a bucket is a rule and not a program."""
    msg = re.sub(r"'[^']*'", "'…'", msg) if not re.search(r"(found|unexpected token:|unexpected) '", msg) else msg
    return re.sub(r'"[^"]*"', '"…"', re.sub(r"\d+", "N", msg))[:110]


def first(diags):
    return next((d for d in diags if d[0] != "warning"), None)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--count", type=int, default=12000)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--show", type=int, default=1)
    ap.add_argument("--marks", action="store_true")
    ap.add_argument("--words", action="store_true")
    ap.add_argument("--top", type=int, default=60)
    ap.add_argument("--brief", action="store_true", help="one line per way")
    ap.add_argument("--only", default="", help="only buckets that match")
    o = ap.parse_args()
    pool = seeds()
    progs = marks() if o.marks else mutants(pool, o.count, o.seed)

    with tempfile.TemporaryDirectory() as d, concurrent.futures.ThreadPoolExecutor(JOBS) as ex:
        size = max(1, (len(progs) + JOBS - 1) // JOBS)

        def js(k):
            part = [p[1] for p in progs[k:k + size]]
            f = os.path.join(d, f"batch{k}.json")
            with open(f, "w", encoding="utf-8") as h:
                json.dump(part, h)
            r = subprocess.run(["node", str(HERE / "check_many.mjs"), f], capture_output=True, text=True, timeout=900)
            if r.returncode:
                sys.exit("check_many.mjs: " + r.stderr[-800:])
            return json.loads(r.stdout)

        theirs = [x for part in ex.map(js, range(0, len(progs), size)) for x in part]
        ours = list(ex.map(lambda a: rust(a[1][1], d, a[0]), enumerate(progs)))

    buckets = collections.defaultdict(list)
    for (name, src), r, j in zip(progs, ours, theirs):
        a, b = first(r), first(j)
        if (a is None) != (b is None) or (a and a[0] == "crash") or (b and b[0] == "crash"):
            key = f"R {shape(a[1]) if a else 'accepts'}  |  B {shape(b[1]) if b else 'accepts'}"
        elif o.words and a and a[1:] != b[1:]:
            part = "words" if a[1] != b[1] else "help" if a[4] != b[4] else "place"
            key = f"{part}: R {shape(a[1])}  |  B {shape(b[1])}"
        else:
            continue
        buckets[key].append((name, src, a, b))

    used, bad = set(), []
    for key, items in sorted(buckets.items(), key=lambda kv: -len(kv[1])):
        k = next((i for i, (pat, _) in enumerate(KNOWN) if re.search(pat, key)), None)
        if k is not None:
            used.add(k)
        else:
            bad.append((key, items))
    refused = sum(1 for r in ours if first(r))
    # A declared difference that is gone has to leave the list.
    stale = [pat for i, (pat, _) in enumerate(KNOWN) if i not in used] if o == ap.parse_args([]) else []
    for pat in stale:
        print(f"KNOWN no longer matches anything: {pat}")
    n = sum(len(i) for _, i in bad)
    print(f"grammar: {len(progs)} programs from {len(pool)}, {refused} refused by `zymbol check`; "
          f"{n} differ in {len(bad)} ways, {sum(map(len, buckets.values())) - n} explained")
    for key, items in [b for b in bad if re.search(o.only, b[0])][:o.top]:
        if o.brief:
            name, src, a, b = min(items, key=lambda i: len(i[1]))
            print(f"{len(items):4} {key}   ⟪{src.split(chr(10))[((a or b)[2] or 1) - 1].strip()[:70]}⟫ {(a or b)[3]}")
            continue
        print(f"\n{len(items):5}  {key}")
        for name, src, a, b in sorted(items, key=lambda i: len(i[1]))[:o.show]:
            at = (a or b)[2] or 1
            lines = src.split("\n")
            print(f"       {name}:{at}   R {(a or [''])[2:4]}  B {(b or [''])[2:4]}")
            print("         " + "\n         ".join(lines[max(0, at - 2):at + 1]))
            if o.words and a and b and a[4] != b[4]:
                print(f"         help R: {a[4]}\n         help B: {b[4]}")
    return 1 if bad or stale else 0


if __name__ == "__main__":
    sys.exit(main())
