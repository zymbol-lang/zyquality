#!/usr/bin/env python3
"""Do the four engines answer the same to a program that nobody wrote?

    ./answers.py                       # the gate: a fixed seed
    ./answers.py --count 40000 --seed 9
    ./answers.py --show 3

The programs are those of `mutate.py`, and here the ones `zymbol check` takes are
run: standard output, exit code and the words of the error have to be the same in
`zyvm`, `zytw`, `zyjs` and `zyjsvm`. No program that starts a command, opens a
file or asks for the keyboard is used: a mutated command could be any command.
"""

import argparse
import collections
import concurrent.futures
import os
import pathlib
import random
import re
import subprocess
import sys
import tempfile

import mutate

HERE = pathlib.Path(__file__).resolve().parent
WEB = pathlib.Path(os.environ.get("ZYMBOL_WEB", HERE.parent.parent / "web"))
NODE = ["node", "--max-old-space-size=512"]
ENGINES = {
    "zyvm": [mutate.ZYMBOL, "run", "--deny", "shell,sub,io,net,db,stdin", "--max-memory", "1GiB"],
    "zytw": [mutate.ZYMBOL, "run", "--tw", "--deny", "shell,sub,io,net,db,stdin", "--max-memory", "1GiB"],
    "zyjs": NODE + [str(WEB / "tests/run_one.mjs")],
    "zyjsvm": NODE + [str(WEB / "tests/run_one_vm.mjs")],
}
# What reaches outside the program, and what waits: none of it is mutated.
OUTSIDE = re.compile(r"<\\|</|<#|<<|>>\||>>!|>>~|@~|\bstd/")
PATIENCE = 8     # seconds; a program that does not end is asked no more

# A difference that is known and has somewhere to be read about, as in `mutate.py`.
KNOWN = []


def answer(engine, path, patience=PATIENCE):
    try:
        r = subprocess.run(ENGINES[engine] + [path], capture_output=True, timeout=patience, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return None
    out = r.stdout.decode("utf-8", "replace")
    err = re.sub(r"\x1b\[[0-9;]*m", "", out + "\n" + r.stderr.decode("utf-8", "replace"))
    said = re.search(r"^(?:Runtime error|error|Parse error).*", err, re.M)
    at = re.search(r"-->.*?:(\d+)", err[said.start():]) if said else None
    # The warnings are `check`'s, which `mutate.py --words` asks about.
    out = re.sub(r"^(?:warning: .*|  --> .*|  = .*|\s*\d* \|.*)\n?", "", re.sub(r"\x1b\[[0-9;]*m", "", out), flags=re.M)
    return out.strip(), r.returncode, said.group() if said else "", at.group(1) if at else ""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--count", type=int, default=6000, help="programs made; about a quarter are taken and run")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--show", type=int, default=1)
    ap.add_argument("--engines", default=",".join(ENGINES))
    ap.add_argument("--only", default="", help="only buckets that match")
    o = ap.parse_args()
    engines = o.engines.split(",")
    pool = [(n, t) for n, t in mutate.seeds() if not OUTSIDE.search(t)]
    made = [(n, t) for n, t in mutate.mutants(pool, o.count, o.seed) if not OUTSIDE.search(t)]
    buckets, ran, endless = collections.defaultdict(list), 0, 0
    with tempfile.TemporaryDirectory() as d, concurrent.futures.ThreadPoolExecutor(mutate.JOBS) as ex:
        def one(a):
            n, (name, src) = a
            if mutate.first(mutate.rust(src, d, n)):
                return None
            f = os.path.join(d, f"p{n}.zy")
            with open(f, "w", encoding="utf-8") as h:
                h.write(src)
            said = {}
            for e in engines:
                said[e] = answer(e, f)
                if said[e] is None and e == engines[0]:
                    return "endless"
                # The others do end: a program that calls ten thousand deep takes
                # the browser's tree-walker seconds on a loaded machine.
                if said[e] is None:
                    said[e] = answer(e, f, PATIENCE * 6)
            return name, src, said

        for r in ex.map(one, enumerate(made)):
            if r is None:
                continue
            if r == "endless":
                endless += 1
                continue
            ran += 1
            name, src, said = r
            groups = collections.defaultdict(list)
            for e, a in said.items():
                groups[a].append(e)
            if len(groups) > 1:
                what = " | ".join(f"{'='.join(es)}: " + ("no end" if a is None else mutate.shape(a[2]) or "ends")
                                  for a, es in groups.items())
                buckets[what].append((name, src, groups))

    used, bad = set(), []
    for key, items in sorted(buckets.items(), key=lambda kv: -len(kv[1])):
        k = next((i for i, (pat, _) in enumerate(KNOWN) if re.search(pat, key)), None)
        if k is None:
            bad.append((key, items))
        else:
            used.add(k)
    # A declared difference that is gone has to leave the list.
    stale = [pat for i, (pat, _) in enumerate(KNOWN) if i not in used] if o == ap.parse_args([]) else []
    for pat in stale:
        print(f"KNOWN no longer matches anything: {pat}")
    n = sum(len(i) for _, i in bad)
    print(f"answers: {len(made)} programs, {ran} run in {len(engines)} engines, {endless} without an end; "
          f"{n} answered in two ways or more")
    for key, items in [b for b in bad if re.search(o.only, b[0])]:
        print(f"\n{len(items):5}  {key}")
        for name, src, groups in sorted(items, key=lambda i: len(i[1]))[:o.show]:
            print(f"       {name}\n         " + src.rstrip().replace("\n", "\n         "))
            for a, es in groups.items():
                print(f"       {'='.join(es)}: " + ("no end" if a is None else f"{a[0][-160:]!r} exit {a[1]} {a[2]} line {a[3]}"))
    return 1 if bad or stale else 0


if __name__ == "__main__":
    sys.exit(main())
