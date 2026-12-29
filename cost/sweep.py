#!/usr/bin/env python3
"""Every way to grow, edit and read a value × every place it can live × every engine.

`run.py` holds the cases somebody thought of, and each quadratic cost this project
fixed was one spelling away from another nobody had tried: `s = s x` was fixed and
`s = s$++ x` was not, for ten weeks. So this writes the product and asks each cell
one thing: with the size ×4, does the work go ×4 or ×16?

Two instruments, because each is blind to what the other sees. `--count` (the Rust
engines) is exact and sees a copy; the clock sees a scan too. The size of a timed
cell is found by growing it until it lasts longer than the noise.

    sweep.py                          every cell; some minutes
    sweep.py --counted                the exact counts alone: what the gate runs
    sweep.py --only 'text/' --engines zyvm,zytw
    sweep.py --show 'text/x=x$++c' --place module       print the program

Exit 0 when no cell is quadratic but those `KNOWN` below explains, 1 when one is
or two engines disagree about the answer, 2 when nothing could be asked or the
clock does not see a loop inside a loop.
"""

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from run import COUNTING, ENGINES, ZYMBOL

# ── What is asked ────────────────────────────────────────────────────────────
#
# (id, how X starts, one turn). X is the value and i the turn, 1..N. A start
# that says N is as large as the loop is long.

LINES = "'x'$* N"
ROW = "mk(N)"            # [1, …, N]
KEYS = "keys(N)"         # #(k1: 1, …)
ROWS = "rows(N)"         # [[1,2,3], …]

TURNS = [
    # A text that grows.
    ("text/x=x s", '""', 'X = X "a"'),
    ("text/x=x s s", '""', 'X = X "a" "b"'),
    ("text/x=x c", '""', "X = X 'c'"),
    ("text/x=x n", '""', "X = X i"),
    ("text/x=x$++s", '""', 'X = X$++ "a"'),
    ("text/x=x$++c", '""', "X = X$++ 'c'"),
    ("text/x=x$++s s", '""', 'X = X$++ "a" i'),
    ("text/x$++s", '""', 'X$++ "a"'),
    ("text/x$++s n", '""', 'X$++ "a" i'),
    ("text/x=interp", '""', 'X = "{X}a"'),
    ("text/x=(x s)", '""', 'X = (X "a")'),
    ("text/x=x (s s)", '""', 'X = X ("a" i)'),
    ("text/x=x if", '""', '? i > 0 { X = X "a" }'),
    ("text/x=x$+s", '""', 'X = X$+ "a"'),
    ("text/x$+s", '""', 'X$+ "a"'),
    # A text of N, edited and read.
    ("text/x[i]$~", LINES, "X[i]$~ 'b'"),
    ("text/x=x[i]$~", LINES, "X = X[i]$~ 'b'"),
    ("text/pop", LINES, "X$-[-1]"),
    ("text/x=pop", LINES, "X = X$-[-1]"),
    ("text/x[i]", LINES, "? X[i] == 'q' { >> 1 }"),
    ("text/x[-i]", LINES, "? X[-i] == 'q' { >> 1 }"),
    ("text/x$#", LINES, "? X$# == 0 { >> 1 }"),
    ("text/slice", LINES, '? X$[i..i] == "q" { >> 1 }'),
    ("text/é[i]", "'é'$* N", "? X[i] == 'q' { >> 1 }"),
    ("text/é[i]$~", "'é'$* N", "X[i]$~ 'ñ'"),
    ("text/é slice", "'é'$* N", '? X$[i..i] == "q" { >> 1 }'),
    ("text/x#?", LINES, "z = X#?"),
    ("text/y=x", LINES, "y = X"),
    ("text/x==", LINES, '? X == "q" { >> 1 }'),
    # An array that grows.
    ("array/x$+v", "[]", "X$+ i"),
    ("array/x=x$+v", "[]", "X = X$+ i"),
    ("array/x$++v v", "[]", "X$++ i i"),
    ("array/x=x$++v", "[]", "X = X$++ i"),
    ("array/x=x$++v v", "[]", "X = X$++ i i"),
    ("array/x=(x$+v)", "[]", "X = (X$+ i)"),
    ("array/x$+v$+v", "[]", "X = X$+ i$+ i"),
    ("array/x$+[1,2]", "[]", "X$+ [i, i]"),
    ("array/x$+x$#", "[]", "X$+ X$#"),
    ("array/x$+x[-1]", "[1]", "X$+ (X[-1] + 1)"),
    ("array/x=x$+x$#", "[]", "X = X$+ X$#"),
    # An array of N, edited and read.
    ("array/x[i]$~", ROW, "X[i]$~ 0"),
    ("array/x=x[i]$~", ROW, "X = X[i]$~ 0"),
    ("array/x[i]$~x[i]", ROW, "X[i]$~ (X[i] + 1)"),
    ("array/x=x[i]$~x[i]", ROW, "X = X[i]$~ (X[i] + 1)"),
    ("array/pop", ROW, "X$-[-1]"),
    ("array/x=pop", ROW, "X = X$-[-1]"),
    ("array/pop n", ROW, "X$-[X$#]"),
    ("array/dequeue", ROW, "X$-[1]"),
    ("array/x=dequeue", ROW, "X = X$-[1]"),
    ("array/push front", "[]", "X$+[1] i"),
    ("array/x[i]", ROW, "? X[i] == 0 { >> 1 }"),
    ("array/x[-1]", ROW, "? X[-1] == 0 { >> 1 }"),
    ("array/x$#", ROW, "? X$# == 0 { >> 1 }"),
    ("array/slice", ROW, "z = X$[i..i]"),
    ("array/x#?", ROW, "z = X#?"),
    ("array/y=x", ROW, "y = X"),
    ("array/swap", ROW, "t = X[i]\nX[i]$~ X[1]\nX[1]$~ t"),
    ("array/x[[i]]", ROW, "z = X[[i]]"),
    # Rows, and collections inside collections.
    ("rows/x[i>j]", ROWS, "? X[i>2] == 0 { >> 1 }"),
    ("rows/x[i>j]$~", ROWS, "X[i>2]$~ 0"),
    ("rows/x=x[i>j]$~", ROWS, "X = X[i>2]$~ 0"),
    ("rows/r=x[i]", ROWS, "r = X[i]\n? r[1] == 0 { >> 1 }"),
    ("rows/x[i]$+v", ROWS, "X[i]$+ 9"),
    ("rows/x$+[..]", "[]", "X$+ [i, i]"),
    ("rows/x$+(..)", "[]", "X$+ (i, i)"),
    ("rows/x$+#(..)", "[]", "X$+ #(a: i)"),
    ("rows/one x[1]$+v", "[[0], [0]]", "X[1]$+ i"),
    ("rows/one x[1]$~+", "[[0], [0]]", "X[1]$~ (X[1]$+ i)"),
    ("rows/one x[1>i]$~", "[mk(N), [0]]", "X[1>i]$~ 0"),
    ("rows/one x[1>i]", "[mk(N), [0]]", "? X[1>i] == 0 { >> 1 }"),
    # Read and grown in the same turn: what one instruction reads, the next edit
    # must not find still held. No cell above asks it, and the default engine
    # copied everything (ZYVM-038).
    ("mixed/y=x[1], x$+v", "[1]", "y = X[1]\nX$+ i"),
    ("mixed/y=x[1], push", "[1]", "y = X[1]\naddo(X<~, i)"),
    ("mixed/push x[-1]", "[1]", "addo(X<~, X[-1] + 1)"),
    ("mixed/? x[1], x$+v", "[1]", "? X[1] > 0 { X$+ i }"),
    ("mixed/?? x[1], x$+v", "[1]", "?? X[1] { 1 => { X$+ i }\n _ => { X$+ 2 } }"),
    ("mixed/? x$?v, x$+v", "[1]", "? X$? 1 { X$+ i }"),
    ("mixed/x==y, x$+v", "[1]", "? X == [2] { >> 1 }\nX$+ i"),
    ("mixed/slice, x$+v", "[1]", "y = X$[1..1]\nX$+ i"),
    ("mixed/f(x), x$+v", "[1]", "y = first(X)\nX$+ i"),
    ("mixed/f(x$#), x$+v", "[1]", "y = inc(X$#)\nX$+ i"),
    ("mixed/>> x[1], x$+v", "[1]", '? i == 1 { >> X[1] "" ¶ }\nX$+ i'),
    ("mixed/@ x[1], x$+v", "[1]", "@ k:1..X[1] { X$+ i }"),
    ("mixed/swap, x$+v", "[1, 2]", "t = X[1]\nX[1]$~ X[-1]\nX[-1]$~ t\nX$+ 1"),
    ("mixed/text x[1], x$+c", '"a"', "y = X[1]\nX$+ 'b'"),
    ("mixed/text x$#, x=x s", '"a"', 'y = X$#\nX = X "b"'),
    ("mixed/rows x[1>1], x[1]$+v", "[[1], [2]]", "y = X[1>1]\nX[1]$+ i"),
    ("mixed/rows x[1]$#, x[1]$+v", "[[1], [2]]", "y = X[1]$#\nX[1]$+ i"),
    ("mixed/d.a[1], d.a$+v", "#(n: 0, a: [1])", "y = X.a[1]\nX.a$+ i"),
    ("mixed/d.a$#, d.a$+v", "#(n: 0, a: [1])", "y = X.a$#\nX.a$+ i"),
    ("mixed/d.a$?v, d.a$+v", "#(n: 0, a: [1])", "? X.a$? 1 { X.a$+ i }"),
    ("mixed/f(d.a), d.a$+v", "#(n: 0, a: [1])", "y = first(X.a)\nX.a$+ i"),
    ("mixed/d.n$~, d.a$+v", "#(n: 0, a: [1])", "X.n$~ (X.n + 1)\nX.a$+ X.n"),
    ("mixed/d.a[1]$~d.a[-1]", "#(n: 0, a: [1])", "X.a[1]$~ X.a[-1]\nX.a$+ i"),
    ("mixed/d.t[1], d.t$++s", '#(n: 0, t: "a")', 'y = X.t[1]\nX.t$++ "b"'),
    # A dictionary.
    ("dict/x[k]$~ new", "#()", 'X["k{i}"]$~ i'),
    ("dict/x=x[k]$~", "#()", 'X = X["k{i}"]$~ i'),
    ("dict/x[k]$~", KEYS, 'X["k{i}"]$~ 0'),
    ("dict/x[k]$~x[k]", KEYS, 'X["k{i}"]$~ (X["k{i}"] + 1)'),
    ("dict/x[k]", KEYS, '? X["k{i}"] == 0 { >> 1 }'),
    ("dict/x$?k", KEYS, '? X$? "z{i}" { >> 1 }'),
    ("dict/x$#", KEYS, "? X$# == 0 { >> 1 }"),
    ("dict/x$-k", KEYS, 'X$-["k{i}"]'),
    ("dict/x$-k last", KEYS, 'j = N + 1 - i\nX$-["k{j}"]'),
    # A record: what an application keeps its state in.
    ("record/a$+v", "#(n: 0, a: [])", "X.a$+ i"),
    ("record/[a]$+v", "#(n: 0, a: [])", 'X["a"]$+ i'),
    ("record/a$~a$+v", "#(n: 0, a: [])", "X.a$~ (X.a$+ i)"),
    ("record/t$++s", '#(n: 0, t: "")', 'X.t$++ "a"'),
    ("record/t$~t s", '#(n: 0, t: "")', 'X.t$~ (X.t "a")'),
    ("record/n$~ beside N", "#(n: 0, a: mk(N))", "X.n$~ (X.n + 1)"),
    ("record/a[i]", "#(n: 0, a: mk(N))", '? X["a">i] == 0 { >> 1 }'),
    ("record/a[i]$~", "#(n: 0, a: mk(N))", 'X["a">i]$~ 0'),
    ("record/b=x.a", "#(n: 0, a: mk(N))", "b = X.a\n? b[i] == 0 { >> 1 }"),
    ("record/a$#", "#(n: 0, a: mk(N))", "? X.a$# == 0 { >> 1 }"),
    ("record/deep", "#(b: #(n: 0, a: mk(N)))", 'X["b">"n"]$~ i'),
    # Handed to a function, and given back.
    ("call/reads", ROW, "? first(X) == 0 { >> 1 }"),
    ("call/reads text", LINES, "? first(X) == 'q' { >> 1 }"),
    ("call/reads dict", KEYS, '? key(X) == 0 { >> 1 }'),
    ("call/x=f(x) array", "[]", "X = add(X, i)"),
    ("call/x=f(x) text", '""', 'X = tail(X, "a")'),
    ("call/x=f(x) dict", "#()", "X = put(X, i)"),
    ("call/x=f(x~) array", "[]", "X = addw(X, i)"),
    ("call/x<~ array", "[]", "addo(X<~, i)"),
    ("call/x<~ text", '""', 'tailo(X<~, "a")'),
    ("call/(x,n)=f(x)", "[]", "(X, n) = two(X, i)"),
    ("call/lambda", ROW, "g = a -> a[1]\n? g(X) == 0 { >> 1 }"),
    ("call/pipe", ROW, "? (X |> first) == 0 { >> 1 }"),
]

# One operation over a value of N, or a loop that is not `@ i:1..N`.
WHOLE = [
    ("loop/@c:text", "s = 'x'$* N\nn = 0\n@ c:s { ? c == 'x' { n++ } }\n>> n ¶"),
    ("loop/@c:é", "s = 'é'$* N\nn = 0\n@ c:s { ? c == 'é' { n++ } }\n>> n ¶"),
    ("loop/@v:array", "a = mk(N)\nn = 0\n@ v:a { n = n + v }\n>> n ¶"),
    ("loop/@v:array, edits it", "a = mk(N)\nn = 0\n@ v:a { n++\na[n]$~ v }\n>> n ¶"),
    ("loop/@r:rows", "a = rows(N)\nn = 0\n@ r:a { n = n + r[1] }\n>> n ¶"),
    ("loop/@(k,v):dict", "d = keys(N)\nn = 0\n@ (k, v):d { ? k <> \"\" { n = n + v } }\n>> n ¶"),
    ("loop/while$#", "a = []\n@ a$# < N { a$+ 1 }\n>> a$# ¶"),
    ("loop/until empty", "a = mk(N)\nn = 0\n@ a$# > 0 { n = n + a[-1]\na$-[-1] }\n>> n ¶"),
    ("loop/caught", "a = mk(N)\nn = 0\n@ i:1..N { !? { n = n + a[i + N] } :! { n++ } }\n>> n ¶"),
    ("loop/caught in f", "bad(a, i) { <~ a[i] }\na = mk(N)\nn = 0\n@ i:1..N { !? { n = n + bad(a, i + N) } :! { n++ } }\n>> n ¶"),
    ("hof/$>", "a = mk(N)$> (x -> x + 1)\n>> a$# ¶"),
    ("hof/$> named", "a = mk(N)$> inc\n>> a$# ¶"),
    ("hof/$> captures N", "b = mk(N)\na = mk(N)$> (x -> b[x])\n>> a$# ¶"),
    ("hof/$|", "a = mk(N)$| (x -> x > 1)\n>> a$# ¶"),
    ("hof/$< sum", "a = mk(N)$< (0, (s, x) -> s + x)\n>> a ¶"),
    ("hof/$< array", "a = mk(N)$< ([], (s, x) -> s$+ x)\n>> a$# ¶"),
    ("hof/$< text", "a = mk(N)$< (\"\", (s, x) -> s \"a\")\n>> a$# ¶"),
    ("hof/$< text $++", "a = mk(N)$< (\"\", (s, x) -> s$++ \"a\")\n>> a$# ¶"),
    ("hof/$< dict", "a = mk(N)$< (#(), (s, x) -> s[\"k{x}\"]$~ x)\n>> a$# ¶"),
    ("hof/$< named", "a = mk(N)$< ([], add)\n>> a$# ¶"),
    ("hof/$^+", "a = mk(N)$^-\n>> a[1] ¶"),
    ("hof/$^ comparator", "a = mk(N)$^ (x, y -> x > y)\n>> a[1] ¶"),
    ("hof/$^ calls", "less(x, y) { <~ x > y }\na = mk(N)$^ (x, y -> less(x, y))\n>> a[1] ¶"),
    ("op/split", "s = \"ab,\"$* N\n>> (s$/ ',')$# ¶"),
    ("op/split s", "s = \"ab, \"$* N\n>> (s$/ \", \")$# ¶"),
    ("op/replace", "s = \"ab,\"$* N\n>> (s$~~[\",\":\";;\"])$# ¶"),
    ("op/replace first N", "s = \"ab,\"$* N\n>> (s$~~[\",\":\";;\":N])$# ¶"),
    ("op/remove all text", "s = \"ab,\"$* N\n>> (s$-- ',')$# ¶"),
    ("op/remove all array", "a = mk(N)$++ 1 1\n>> (a$-- 1)$# ¶"),
    ("op/$?? text", "s = \"ab,\"$* N\n>> (s$?? ',')$# ¶"),
    ("op/$?? array", "a = mk(N)\n>> (a$?? 1)$# ¶"),
    ("op/print array", "a = mk(N)\n>> a ¶"),
    ("op/print each", "@ i:1..N { >> i ¶ }"),
    ("op/text of array", "a = mk(N)\ns = \"{a}\"\n>> s$# ¶"),
    ("op/a==b", "a = mk(N)\nb = mk(N)\n>> (a == b) ¶"),
    ("op/number", "s = '1'$* N\n>> (#|s|)#?[1] ¶"),
    ("op/deep nest", "a = []\n@ i:1..N { a = [a] }\n>> a$# ¶"),
    ("op/many slices", "s = \"ab,\"$* N\nn = 0\n@ i:1..N { n = n + (s$[(3 * i - 2)..(3 * i)])$# }\n>> n ¶"),
    ("std/json encode", "<# std/json => j\na = rows(N)\n>> (j::encode(a))$# ¶"),
    ("std/json encode text", "<# std/json => j\ns = \"a\\\"\"$* N\n>> (j::encode(s))$# ¶"),
    ("std/json encode dict", "<# std/json => j\nd = keys(N)\n>> (j::encode(d))$# ¶"),
    ("std/json decode", "<# std/json => j\ns = \"[\" (\"[1,2],\"$* N) \"0]\"\n>> (j::decode(s))$# ¶"),
    ("std/json decode text", "<# std/json => j\ns = \"\\\"\" (\"a\\\\n\"$* N) \"\\\"\"\n>> (j::decode(s))$# ¶"),
    ("std/json decode dict", "<# std/json => j\ns = j::encode(keys(N))\n>> (j::decode(s))$# ¶"),
    ("std/json decode_map", "<# std/json => j\nd = keys(N)\ns = j::encode(d)\nm = d$> ((k, v) -> k)\n>> (j::decode_map(s, m))$# ¶"),
    ("std/json many", "<# std/json => j\nn = 0\n@ i:1..N { n = n + (j::decode(\"[1,2]\"))$# }\n>> n ¶"),
    ("std/io append", "<# std/io => io\n@ i:1..N { io::append(\"f\", \"ab\\n\") }\n>> (io::read(\"f\"))$# ¶"),
    ("std/io read_lines", "<# std/io => io\nio::write(\"f\", \"ab\\n\"$* N)\nfrom = 0\nn = 0\n@ from >= 0 { (l, from) = io::read_lines(\"f\", from, 1)\nn = n + l$# }\n>> n ¶"),
    ("std/io read_bytes_at", "<# std/io => io\nio::write(\"f\", \"ab\\n\"$* N)\nfrom = 0\nn = 0\n@ from >= 0 { (b, from) = io::read_bytes_at(\"f\", from, 3)\nn = n + b$# }\n>> n ¶"),
    ("std/io bytes", "<# std/io => io\nio::write_bytes(\"f\", (0xE9$* N))\n>> (io::read_bytes(\"f\"))$# ¶"),
    ("std/text upper", "<# std/text => t\n>> (t::upper(\"é\"$* N))$# ¶"),
    ("std/text graphemes", "<# std/text => t\n>> (t::graphemes(\"éa\"$* N))$# ¶"),
    ("std/text utf8", "<# std/text => t\n>> (t::from_utf8(t::utf8(\"é\"$* N)))$# ¶"),
    ("std/term width", "<# std/term => t\n>> t::width(\"éa\"$* N) ¶"),
    ("std/term truncate", "<# std/term => t\n>> (t::truncate(\"éa\"$* N, N))$# ¶"),
    ("std/term pad", "<# std/term => t\n>> (t::center(\"éa\", N))$# ¶"),
    ("call/recursion", "down(a, i) { ? i == 0 { <~ 0 }\n<~ down(a, i - 1) }\na = mk(N)\nn = 0\n@ i:1..(N /! 100) { n = n + down(a, 100) }\n>> n ¶"),
    ("call/makes lambdas", "n = 0\nbig = mk(N)\n@ i:1..N { g = x -> big[x]\nn = n + g(i) }\n>> n ¶"),
    ("name/destructure", "a = mk(N)\nn = 0\n@ i:1..N { (x, y) = (a[i], a)\nn = n + x }\n>> n ¶"),
]

# What a turn may lean on. Functions only: they are also a module's.
HELP = """mk(n) { a = []
 @ i:1..n { a$+ i }
 <~ a }
rows(n) { a = []
 @ i:1..n { a$+ [i, 2, 3] }
 <~ a }
keys(n) { d = #()
 @ i:1..n { d["k{i}"]$~ i }
 <~ d }
inc(x) { <~ x + 1 }
first(a) { <~ a[1] }
key(d) { <~ d.k1 }
add(a, v) { <~ a$+ v }
addw(a~, v) { a$+ v
 <~ a }
addo(a<~, v) { a$+ v }
tail(s, v) { <~ s v }
tailo(s<~, v) { s = s v }
put(d, v) { <~ d["k{v}"]$~ v }
two(a, v) { <~ (a$+ v, v) }
"""

# Where X lives. Each gives main.zy and, for a module, m.zy.
END = ">> {x}$# ¶\n"


def at_top(start, turn):
    return {"main.zy": f"{HELP}x = {start}\n@ i:1..N {{ {turn} }}\n" + END.format(x="x")}


def in_function(start, turn):
    return {"main.zy": f"{HELP}go() {{ x = {start}\n@ i:1..N {{ {turn} }}\n<~ x$# }}\n>> go() ¶\n"}


def by_reference(start, turn):
    return {"main.zy": f"{HELP}step(x<~, i) {{ {turn} }}\nx = {start}\n@ i:1..N {{ step(x<~, i) }}\n" + END.format(x="x")}


def in_module(start, turn):
    m = f"# m {{\n#> {{ init, step, size }}\nx = 0\n{HELP}init() {{ x = {start} }}\nstep(i) {{ {turn} }}\nsize() {{ <~ x$# }}\n}}\n"
    return {"m.zy": m, "main.zy": "<# ./m => m\nm::init()\n@ i:1..N { m::step(i) }\n>> m::size() ¶\n"}


def in_module_loop(start, turn):
    m = f"# m {{\n#> {{ go }}\nx = 0\n{HELP}go() {{ x = {start}\n@ i:1..N {{ {turn} }}\n<~ x$# }}\n}}\n"
    return {"m.zy": m, "main.zy": "<# ./m => m\n>> m::go() ¶\n"}


def in_lambda(start, turn):
    return {"main.zy": f"{HELP}go = n -> {{ x = {start}\n@ i:1..n {{ {turn} }}\n<~ x$# }}\n>> go(N) ¶\n"}


def in_try(start, turn):
    return {"main.zy": f"{HELP}x = {start}\n@ i:1..N {{ !? {{ {turn} }} :! {{ >> _err }} }}\n" + END.format(x="x")}


PLACES = {"top": at_top, "function": in_function, "<~": by_reference, "module": in_module,
          "module loop": in_module_loop, "lambda": in_lambda, "try": in_try}

# Quadratic, and why it stays: (cell and place, as a pattern; engines; the reason).
ALL = ("zyvm", "zytw", "zyjs", "zyjsvm")
KNOWN = [
    (r"call/(x=f\(x\)|x=f\(x~\)|\(x,n\)=f\(x\)).*", ALL,
     "a value: the caller keeps its `x` until the result arrives, or the call is refused. Python's `x = x + [v]`"),
    (r"hof/\$< (array|dict|named|text \$\+\+)", ALL, "the same: what is accumulated is an argument"),
    (r"(call/x<~ (array|text)|mixed/(y=x\[1\], push|push x\[-1\])) @module( loop)?", ALL,
     "`f(X<~)` with the state of a module, which `f` may read while it runs and must find as it was"),
    (r"array/(x=)?dequeue .*|array/push front .*", ALL,
     "an array is contiguous: its front is a memmove, 1.4 ms at 1,000,000 elements. Python's `list.pop(0)`"),
    (r"mixed/(text x\[1\], x\$\+c|d\.t\[1\], d\.t\$\+\+s) .*", ("zyjs", "zyjsvm"),
     "V8 keeps a text that grows in pieces, and joins it whole when one character is read"),
    (r"dict/x\$-k @.*", ("zyjs",),
     "ZYJS-087, open: the keys are an array too, and taking one out closes the gap. 64,000 oldest first, 4.6 s"),
    (r"array/x#\? .*", ALL, "`#?` says whether the elements are of one type, so it looks at them"),
]


def cells(only):
    for cid, start, turn in TURNS:
        for place, wrap in PLACES.items():
            name = f"{cid} @{place}"
            if re.search(only, name):
                yield name, wrap(start, turn.replace("X", "x"))
    for cid, text in WHOLE:
        if re.search(only, cid):
            first, _, rest = text.partition("\n")
            text = f"{first}\n{HELP}{rest}" if first.startswith("<#") else HELP + text
            yield cid, {"main.zy": text + "\n"}


# ── Asking ───────────────────────────────────────────────────────────────────

# Seconds over an empty program: longer than the noise. Node takes a tenth of a
# second to warm up, and read as work it made every cell look linear.
ENOUGH = {"zytw": 0.06, "zyvm": 0.06, "zyjs": 0.35, "zyjsvm": 0.35}
LARGEST = 4_000_000
PATIENCE = 25
COUNT_N = 1500
LIMIT = {"steps": 6.0, "bytes": 7.0, "copied": 6.0, "clock": 7.5}


class Refused(Exception):
    """The engine does not take the program: the form does not exist there."""


def write(where, files, n):
    for name, text in files.items():
        # N is a word of its own; `«` never appears in a program.
        (where / name).write_text(re.sub(r"\bN\b", str(n), text), encoding="utf-8")


def ask(engine, files, n, count=False):
    where = Path(tempfile.mkdtemp(prefix="sweep-"))
    try:
        write(where, files, n)
        cmd = ENGINES[engine](where / "main.zy")
        if count:
            cmd = cmd[:2] + ["--count"] + cmd[2:]
        start = time.monotonic()
        r = subprocess.run(cmd, cwd=where, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=PATIENCE)
        took = time.monotonic() - start
    finally:
        shutil.rmtree(where)
    if r.returncode != 0 or "rror" in r.stdout[:200]:
        raise Refused(next((x for x in (r.stderr + r.stdout).splitlines() if "rror" in x), f"exit {r.returncode}")[:150])
    if count:
        line = next(x for x in r.stderr.splitlines() if x.startswith("count "))
        return r.stdout, {k: int(v) for k, v in re.findall(r"(\w+)=(\d+)", line)}
    return r.stdout, took


def counted(engine, files):
    out, a = ask(engine, files, COUNT_N, True)
    _, b = ask(engine, files, COUNT_N * 4, True)
    # `copied` of a handful is an engine getting started, not a copy that grows.
    return out, {k: b[k] / a[k] if a[k] > COUNT_N / 2 else (0.0 if b[k] < COUNT_N * 4 else 99.0) for k in ("steps", "bytes", "copied")}


def timed(engine, files, idle):
    n, took, enough = 1000, 0.0, ENOUGH[engine]
    while n <= LARGEST:
        took = ask(engine, files, n)[1] - idle
        if took >= enough:
            break
        n *= 4 if took < enough / 4 else 2
    else:
        return n // 2, 1.0      # millions of turns in no time
    try:
        return n, (ask(engine, files, n * 4)[1] - idle) / took
    except subprocess.TimeoutExpired:
        return n, PATIENCE / took


def one(job):
    name, files, engine, idle = job     # `idle` is None when only the counts are asked
    row = {"name": name, "engine": engine, "over": {}, "out": None, "no": None, "n": 0}
    try:
        if engine in COUNTING:
            row["out"], ratios = counted(engine, files)
            row["over"] = {k: r for k, r in ratios.items() if r > LIMIT[k]}
        else:
            row["out"] = ask(engine, files, COUNT_N)[0]
        if idle is None:
            row["n"] = COUNT_N
            return row
        row["n"], ratio = timed(engine, files, idle)
        if ratio > LIMIT["clock"]:
            # Asked again: beside other runs, once is not a reading.
            row["n"], again = timed(engine, files, idle)
            if min(ratio, again) > LIMIT["clock"]:
                row["over"]["clock"] = min(ratio, again)
    except Refused as e:
        row["no"] = str(e)
    except subprocess.TimeoutExpired:
        row["over"]["clock"] = 99.0
    return row


def blind(engine, idle):
    """Why this engine's clock is not to be believed now, if it is not.

    The sweep once said that nothing was quadratic in the browser's engines, and
    it was the clock that saw nothing.
    """
    twice = {"main.zy": "n = 0\n@ i:1..N { @ j:1..i { n++ } }\n>> n ¶\n"}
    once = {"main.zy": "n = 0\n@ i:1..N { n++ }\n>> n ¶\n"}
    (_, square), (_, line) = timed(engine, twice, idle), timed(engine, once, idle)
    if square <= LIMIT["clock"]:
        return f"a loop inside a loop reads as ×{square:.1f}"
    if line > LIMIT["clock"]:
        return f"one loop reads as ×{line:.1f}"
    return None


def known(name, engine):
    return next((why for cell, engines, why in KNOWN if re.fullmatch(cell, name) and engine in engines), None)


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--only", default="", help="cells whose name matches this pattern")
    p.add_argument("--engines", default=",".join(ENGINES))
    p.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) // 3))
    p.add_argument("--counted", action="store_true", help="no clock, so no noise: the engines that count, and copies only")
    p.add_argument("--place", help="with --show")
    p.add_argument("--show", help="print the program of one cell, by its exact id")
    p.add_argument("--refused", action="store_true", help="list too what each engine does not take")
    a = p.parse_args()
    if a.show:
        want = f"{a.show} @{a.place}" if a.place else a.show
        for name, files in cells(""):
            if name == want:
                for f, text in files.items():
                    print(f"// {f}\n{text}")
        return 0
    engines = a.engines.split(",")
    todo = list(cells(a.only))
    if a.counted:
        engines = [e for e in engines if e in COUNTING]
    idle = {e: None if a.counted else min(ask(e, {"main.zy": ">> 1 ¶\n"}, 1)[1] for _ in range(5)) for e in engines}
    for e in [] if a.counted else engines:
        if why := blind(e, idle[e]):
            print(f"NO VERDICT  {e}: {why}")
            return 2
    jobs = [(name, files, e, idle[e]) for name, files in todo for e in engines]
    print(f"{len(todo)} programs, {len(engines)} engines, {a.jobs} at once ({ZYMBOL})")
    start = time.monotonic()
    with ThreadPoolExecutor(a.jobs) as pool:
        rows = list(pool.map(one, jobs))
    table = {}
    for r in rows:
        table.setdefault(r["name"], {})[r["engine"]] = r

    bad = excused = refused = differ = 0
    print(f"\n{'cell':<34}" + "".join(f"{e:<30}" for e in engines))
    for name, by in table.items():
        told, line = False, f"{name:<34}"
        for e in engines:
            r = by[e]
            text = "."
            if r["no"]:
                refused += 1
                text = "refused"
            elif r["over"]:
                why = known(name, e)
                excused, bad = excused + bool(why), bad + (not why)
                text = ("known " if why else "") + " ".join(f"{k}×{v:.0f}" for k, v in r["over"].items()) + f" n={r['n']}"
                told = True
            line += f"{text:<30}"
        outs = {r["out"] for r in by.values() if r["out"] is not None}
        if len(outs) > 1:
            differ += 1
            told, line = True, line + "  THE ANSWERS DIFFER " + " | ".join(sorted(o.strip()[:40] for o in outs))
        some = [e for e in engines if by[e]["no"]]
        if some and (a.refused or len(some) < len(engines)):
            told, line = True, line + f"  {some[0]}: {by[some[0]]['no']}"
        if told:
            print(line.rstrip())
    print(f"\n{len(rows)} cells in {time.monotonic() - start:.0f} s: {bad} quadratic, {excused} known, "
          f"{refused} refused, {differ} with different answers")
    if refused == len(rows):
        return 2
    return 1 if bad or differ else 0


if __name__ == "__main__":
    sys.exit(main())
