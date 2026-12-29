#!/usr/bin/env python3
"""Small programs, each asked of the four engines: the answer, the words and the place.

    ./probes.py                    # the gate: every engine against `probes/NAME.expected`
    ./probes.py --only pipes       # one file
    ./probes.py --regen            # write the goldens from the VM; READ THE DIFF

`mutate.py` makes programs nobody thought of and asks only whether they are
taken. What it finds is written here, one program between two `---`, with what
it has to answer: standard output, exit code and every diagnostic, which the
corpus compares only where a golden was recorded for it.
"""

import argparse
import concurrent.futures
import os
import pathlib
import re
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
WEB = pathlib.Path(os.environ.get("ZYMBOL_WEB", HERE.parent.parent / "web"))
ZYMBOL = os.environ.get("ZYMBOL_BIN", "zymbol")
ENGINES = {
    "zyvm": [ZYMBOL, "run"],
    "zytw": [ZYMBOL, "run", "--tw"],
    "zyjs": ["node", str(WEB / "tests/run_one.mjs")],
    "zyjsvm": ["node", str(WEB / "tests/run_one_vm.mjs")],
}


def programs(path):
    """The programs of a file, after its first line, which says what they are about."""
    return [p.strip("\n") + "\n" for p in path.read_text(encoding="utf-8").split("\n---\n")[1:]]


def answer(engine, src, folder, n):
    f = os.path.join(folder, f"{engine}{n}.zy")
    with open(f, "w", encoding="utf-8") as h:
        h.write(src)
    try:
        r = subprocess.run(ENGINES[engine] + [f], capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return "timeout"
    text = re.sub(r"\x1b\[[0-9;]*m", "", r.stdout + ("" if r.stdout.endswith("\n") or not r.stdout else "\n") + r.stderr)
    text = text.replace(f, "FILE")
    # The source lines a diagnostic quotes are the reader's program again.
    lines = [l.rstrip() for l in text.split("\n") if l.strip() and not re.match(r"\s*\d*\s*\|", l)]
    return "\n".join(lines + [f"exit {r.returncode}"])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", default="")
    ap.add_argument("--regen", action="store_true")
    o = ap.parse_args()
    files = [p for p in sorted((HERE / "probes").glob("*.txt")) if re.search(o.only, p.stem)]
    asked = wrong = 0
    with tempfile.TemporaryDirectory() as d, concurrent.futures.ThreadPoolExecutor(min(12, os.cpu_count() or 4)) as ex:
        for path in files:
            ps = programs(path)
            asked += len(ps)
            engines = ["zyvm"] if o.regen else list(ENGINES)
            said = {e: list(ex.map(lambda a, e=e: answer(e, a[1], d, a[0]), enumerate(ps))) for e in engines}
            golden = path.with_suffix(".expected")
            if o.regen:
                golden.write_text("\n---\n".join(said["zyvm"]) + "\n", encoding="utf-8")
                continue
            want = golden.read_text(encoding="utf-8").rstrip("\n").split("\n---\n")
            if len(want) != len(ps):
                sys.exit(f"{path.name}: {len(ps)} programs and {len(want)} answers — run with --regen and read the diff")
            for i, src in enumerate(ps):
                off = [e for e in ENGINES if said[e][i] != want[i]]
                if off:
                    wrong += 1
                    print(f"\n{path.stem} #{i + 1}\n    " + src.rstrip().replace("\n", "\n    "))
                    print("  wanted\n    " + want[i].replace("\n", "\n    "))
                    for e in off:
                        print(f"  {e}\n    " + said[e][i].replace("\n", "\n    "))
    if not asked:
        return 2
    print(f"\nprobes: {asked} programs, " + ("goldens written" if o.regen else f"{wrong} wrong in some engine"))
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
