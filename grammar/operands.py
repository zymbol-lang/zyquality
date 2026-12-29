#!/usr/bin/env python3
"""Every operator with every kind of value, in the four engines.

    ./operands.py                 # the gate
    ./operands.py --only '\\$-'    # only the forms that match
    ./operands.py --show 3        # that many rows of each form that differs

A row is one form of `ONE` or `TWO` with one or two of `VALUES` in it, run inside
its own `!?`, so what it answers is a value or a refusal: its family and every word.
`say(n)` prints `n` and gives it, and `boom(n)` prints it and fails, so the order in
which the parts are worth something is part of the answer; `boom` is also one more
`w` for every form.
The values come out of a function, so nothing about them is known before the
program runs. What the engines say has to be the same, row by row.

A new operator is one line here.
"""

import argparse
import collections
import concurrent.futures
import os
import re
import sys
import tempfile

import answers

VALUES = [
    "##_", "0", "3", "-2", "2.5", "3.0", "'b'", '""', '"abc"', '"7"', '"-1.5"', "#1", "#0",
    "[]", "[3, 1, 2]", '["b", "a"]', "[[1, 2], [3, 4]]", "(1, 2, 3)", '(1, "a")', "#()", '#(a: 1, b: "x")', "(x -> x)",
]
# `v` alone.
ONE = """
v
v#?
-v
+v
!v
v$!
v$!!
v$#
##.v
###v
##!v
#|v|
#.2|v|
#!1|v|
#,|v|
#,.2|v|
#^|v|
#^.2|v|
#^!1|v|
#.n|v|
#!n|v|
#,.n|v|
#^!n|v|
0x|v|
0b|v|
0o|v|
0d|v|
|v|
v$^+
v$^-
v$^ (a, b -> a > b)
v$> (e -> e)
v$| (e -> #1)
v$< (0, (a, e -> a))
v[1]
v[-1]
v[9]
v[0]
v["a"]
v[1>1]
v[1;2]
v[[1];[2]]
v.a
v()
v(1)
v |> v(_)
v$[1..2]
v$[..2]
v$[2..]
v$[3..1]
v$[0..1]
v$[1:2]
v$[-2:1]
v$[1:9]
v$-[1]
v$-["a"]
v$-[9]
v$-[1..2]
v$-[..]
v$-[2..]
v$-[1:2]
v$-[2:9]
{ @ e:v { >> e "," } }
{ @ i:1..v { >> i "," } }
{ @ i:v..1 { >> i "," } }
{ @ i:1..9:v { >> i "," } }
{ @ v { >> "." @! } }
{ ? v { >> "yes" } _ { >> "no" } }
{ c = 0  [a, b] = v  >> a "," b }
{ c = 0  [a, *b] = v  >> a "," b }
{ c = 0  (a, *b) = v  >> a "," b }
{ c = 0  #(a: c) = v  >> c }
{ x = v  x += 1  >> x }
{ x = v  x++  >> x }
{ x = v  x-- >> x }
{ x = v  x$+ 1  >> x }
{ x = v  x$+ "z"  >> x }
{ x = v  x[1]$~ 5  >> x }
{ x = v  x["a"]$~ 5  >> x }
{ x = v  x.a$~ 5  >> x }
{ x = v  x[1>1]$~ 5  >> x }
{ x = v  x[1]$~ x[1] + 2  >> x }
{ x = v  x$-[1]  >> x }
{ x = v  x$-[1..2]  >> x }
{ x = v  x$-[1:1]  >> x }
{ x = v  x$+[1] 5  >> x }
v$~~[say("b"):say("c"):say(1)]
v$~~[say("b"):say(5):boom(1)]
v$[say(1)..say(2)]
v$[say(1)..boom(2)]
v$[say(1):boom(2)]
v$-[say(1)..say(2)]
v$-[say(1)..boom(2)]
v$-[say(1):boom(2)]
v$+[say(1)] say(5)
v$+[say(1)] boom(5)
v$+[say("a")] boom(5)
v$+[say(0)] boom(5)
{ x = v  x$+[say("a")] boom(5)  >> x }
{ x = v  x[say("z")]$~ boom(5)  >> x }
{ x = v  x[1]$+[say(0)] boom(5)  >> x }
v$~~[say(5):say(5):say("a")]
v$[say("a")..boom(2)]
v$-[say("a")..boom(2)]
v$++ say(1) say(2) boom(3)
v$< (say(0), (a, e -> a))
v[(say(1))>(say(1))]
v[(say(1))>(boom(1))]
v[[(say(1))];[(boom(2))]]
[say(1), v, boom(2)]
{ x = v  x[say(1)]$~ say(5)  >> x }
{ x = v  x[say(1)]$~ boom(5)  >> x }
{ x = v  x[boom(1)]$~ say(5)  >> x }
{ x = v  x[(say(1))>(say(1))]$~ say(5)  >> x }
{ x = v  x$++ say(1) boom(2)  >> x }
{ x = v  x$+[say(1)] boom(5)  >> x }
{ x = v  x$-[say(1)..boom(2)]  >> x }
{ x = v  x[1]$+ say(5)  >> x }
{ x = v  x[1]$+ boom(5)  >> x }
{ x = v  x[1]$++ say(1) boom(2)  >> x }
{ x = v  x["a"]$/ boom(1)  >> x }
{ c = 0  [a, b] = [boom(1), v]  >> a b }
?? v { 0 => "zero"  "abc" => "text"  _ => "other" }
?? v { 1..5 => "in"  _ => "other" }
?? v { 'a'..'c' => "in"  _ => "other" }
?? v { > 2 => "more"  _ => "other" }
?? v { < "b" => "less"  _ => "other" }
?? v { == 3.0 => "same"  _ => "other" }
?? v { [1, 2] => "list"  _ => "other" }
"<{v}>"
v "|" v
""".strip().split("\n")
# `v` with `w`.
TWO = """
v + w
v - w
v * w
v / w
v /! w
v % w
v ^ w
v == w
v <> w
v < w
v <= w
v > w
v >= w
v && w
v || w
v$? w
v$?? w
v$+ w
v$- w
v$-- w
v$/ w
v$++ w
v$~~["b":w]
v$~~[w:"-"]
v$* w
v[w]
v[1>w]
v$[w..2]
v$[1..w]
v$[1:w]
v$-[w]
v$-[1..w]
v$-[w:1]
v$+[w] 5
v$+[1] w
v$> w
v$| w
v$< (w, (a, e -> a + e))
{ x = v  x += w  >> x }
{ x = v  x[1]$~ w  >> x }
{ x = v  x[w]$~ 5  >> x }
{ x = v  x[1>w]$~ 5  >> x }
{ x = v  x$+ w  >> x }
{ x = v  x$+[w] 5  >> x }
{ x = v  x$-[w]  >> x }
{ x = v  x$- w  >> x }
{ x = v  x$++ w  >> x }
{ @ i:v..w { >> i "," } }
""".strip().split("\n")


def program(form, two):
    arms = "\n".join(f"        {i} => {v}" for i, v in enumerate(VALUES))
    out = [f"pick(k) {{\n    <~ ?? k {{\n{arms}\n        _ => 0\n    }}\n}}",
           "say(n) {\n    >> \"<\" n \">\"\n    <~ n\n}", "boom(n) {\n    >> \"<\" n \"!\"\n    <~ 1 % 0\n}", "n = 1"]
    for i in range(len(VALUES)):
        for j in range(len(VALUES) + 1) if two else [0]:
            # Two spaces between statements are a line: a value is read as far as it goes.
            body = (form[2:-2] if form.startswith("{ ") else f">> ({form})").replace("  ", "\n")
            fails = two and j == len(VALUES)
            if fails and form in ("v$> w", "v$| w"):
                continue  # a parenthesis there begins a lambda
            if fails:
                body = re.sub(r"\bw\b", "(boom(0))", body)
            take = f"v = pick({i})\n" + (f"w = pick({j})\n" if two and not fails else "")
            out.append(f'!? {{\n{take}>> "{i} {j}: "\n{body}\n>> ¶\n}} :! {{ >> " " _err ¶ }}')
    return "\n".join(out) + "\n"


def power(text):
    """A Float power to 12 digits. The last is the mathematics library's: 2.5 ^ 2.5
    ends in 6 with glibc and with Node 24, and in 5 with Node 22."""
    return re.sub(r"-?\d+\.\d{12,}", lambda m: f"{float(m[0]):.12g}", text)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", default="")
    ap.add_argument("--show", type=int, default=2)
    ap.add_argument("--engines", default=",".join(answers.ENGINES))
    o = ap.parse_args()
    engines = o.engines.split(",")
    forms = [(f, False) for f in ONE] + [(f, True) for f in TWO]
    forms = [f for f in forms if re.search(o.only, f[0])]
    wrong, rows, cut = 0, 0, []
    with tempfile.TemporaryDirectory() as d, concurrent.futures.ThreadPoolExecutor(answers.mutate.JOBS) as ex:
        def one(a):
            n, (form, two) = a
            f = os.path.join(d, f"f{n}.zy")
            with open(f, "w", encoding="utf-8") as h:
                h.write(program(form, two))
            return form, two, {e: answers.answer(e, f) for e in engines}

        for form, two, said in ex.map(one, enumerate(forms)):
            table = {}
            for e, a in said.items():
                lines = (a[0] if a else "").split("\n")
                table[e] = {m[1]: m[2] for l in lines for m in [re.match(r"(\d+ \d+): ?(.*)", l)] if m}
                if a is None or a[2]:
                    table[e]["end"] = "no end" if a is None else f"{a[2]} (line {a[3]})"
            keys = sorted({k for t in table.values() for k in t}, key=lambda k: [int(x) if x.isdigit() else 999 for x in k.split()])
            rows += len(keys)
            if len(keys) < len(VALUES) * (len(VALUES) if two else 1):
                cut.append(f"{form}  — {next(iter(table.values())).get('end', '')}")
            bad = []
            for k in keys:
                groups = collections.defaultdict(list)
                for e in engines:
                    a = table[e].get(k, "(nothing)")
                    groups[power(a) if form == "v ^ w" else a].append(e)
                if len(groups) > 1:
                    bad.append((k, groups))
            if bad:
                wrong += len(bad)
                print(f"{form}   {len(bad)} of {len(keys)}")
                for k, groups in bad[:o.show]:
                    if k == "end":
                        print("    the program")
                    else:
                        i, j = map(int, k.split())
                        print(f"    v = {VALUES[i]}" + (f"   w = {(VALUES + ['boom(0)'])[j]}" if two else ""))
                    for a, es in groups.items():
                        print(f"        {'='.join(es):22} {a[:150]}")
    for c in cut:
        print(f"not every row answered: {c}")
    print(f"operands: {len(forms)} forms, {rows} rows in {len(engines)} engines; {wrong} answered in two ways or more")
    return 1 if wrong or cut else 0


if __name__ == "__main__":
    sys.exit(main())
