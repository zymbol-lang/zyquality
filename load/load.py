#!/usr/bin/env python3
"""Traffic that looks like somebody's, against a service written in Zymbol.

`depot.zy` keeps files that come up in pieces and go down in ranges, and adds up
the readings of some sensors. This sends both at once and asks two things:

- did everything arrive as it left: the SHA-256 of each file, after going up and
  coming down, and on the server's disk; each reading counted once;
- what did it cost: MiB a second, and how long each kind of request waited.

The clients behave as clients do. Pieces go up in any order, over several
connections; some are cut half way and sent again, some are sent twice, some in
chunks; a file is closed before it is whole; a download is cut and goes on from
where it was. The files and the faults come from `--seed`, so a run repeats.

    load.py                       starts the service, about half a minute
    load.py --at HOST:PORT        against one already running, on this machine or not

Exit 0 when everything arrived whole, 1 when something did not, 2 when it could
not run. The times grade a machine as much as an engine, so they decide nothing.
"""

import argparse
import hashlib
import http.client
import json
import multiprocessing
import os
import random
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
KIB, MIB = 1024, 1024 * 1024
LIMIT = 60  # seconds any one request may take


class Wrong(Exception):
    """The service did not do what it says it does."""


class Client:
    """One connection, kept open and opened again when it is lost."""

    def __init__(self, at, times):
        self.at, self.times, self.c = at, times, None

    def cut(self):
        if self.c:
            self.c.close()
        self.c = None

    def connection(self):
        if not self.c:
            self.c = http.client.HTTPConnection(*self.at, timeout=LIMIT)
        return self.c

    def ask(self, kind, method, path, body=None, headers=None, expect=(200,), chunks=False):
        c = self.connection()
        start = time.perf_counter()
        c.request(method, path, body, headers or {}, encode_chunked=chunks)
        r = c.getresponse()
        data = r.read()
        self.times.setdefault(kind, []).append(time.perf_counter() - start)
        if r.will_close:
            self.cut()
        if r.status not in expect:
            raise Wrong(f"{method} {path}: {r.status} {data[:120]!r}, expected {expect}")
        return r, data


def a_size(rng):
    """Mostly documents, some photographs, a few recordings."""
    kind = rng.random()
    if kind < 0.6:
        return rng.randint(1, 300 * KIB)
    if kind < 0.9:
        return rng.randint(500 * KIB, 3 * MIB)
    return rng.randint(4 * MIB, 12 * MIB)


def put(client, rng, faults, path, piece):
    """Send a piece, as badly as `faults` says."""
    fault = rng.random()
    if fault < 0.05 and len(piece) > 1:
        # The line drops with the piece half way.
        c = client.connection()
        c.putrequest("PUT", path)
        c.putheader("Content-Length", str(len(piece)))
        c.endheaders()
        c.send(piece[: rng.randint(1, len(piece) - 1)])
        client.cut()
        faults["cut"] += 1
    if 0.05 <= fault < 0.10:
        client.ask("piece up", "PUT", path, piece, expect=(204,))
        faults["twice"] += 1
    if 0.10 <= fault < 0.30:
        step = rng.randint(1000, 40000)
        parts = (piece[i : i + step] for i in range(0, len(piece), step))
        client.ask("piece up", "PUT", path, parts, {"Transfer-Encoding": "chunked"}, (204,), True)
        faults["in chunks"] += 1
    else:
        client.ask("piece up", "PUT", path, piece, expect=(204,))


def one_file(at, seed, times, faults):
    rng = random.Random(seed)
    data = rng.randbytes(a_size(rng))
    step = rng.choice([64, 128, 256, 512]) * KIB
    pieces = [data[i : i + step] for i in range(0, len(data), step)]
    main = Client(at, times)
    _, answer = main.ask("new file", "POST", "/files",
                         json.dumps({"size": len(data), "pieces": len(pieces)}), expect=(201,))
    name = f"/files/{json.loads(answer)['id']}"

    order = list(range(1, len(pieces) + 1))
    rng.shuffle(order)
    late = order.pop() if rng.random() < 0.2 else None
    # Two connections up at once, as a browser would.
    failed = []

    def send(numbers, own, client):
        try:
            for n in numbers:
                put(client, own, faults, f"{name}/{n}", pieces[n - 1])
        except Exception as e:  # noqa: BLE001 — told below, on the thread that asked
            failed.append(e)

    beside = Client(at, times)
    other = threading.Thread(target=send, args=(order[1::2], random.Random(seed + "b"), beside))
    other.start()
    send(order[::2], rng, main)
    other.join()
    beside.cut()
    if failed:
        raise failed[0]
    if late:
        _, answer = main.ask("close early", "POST", f"{name}/end", expect=(409,))
        if json.loads(answer) != {"missing": [late]}:
            raise Wrong(f"{name}: it lacks {late} and says {answer!r}")
        faults["closed early"] += 1
        put(main, rng, faults, f"{name}/{late}", pieces[late - 1])
    main.ask("join", "POST", f"{name}/end")

    got = bytearray()
    while len(got) < len(data):
        to = min(len(got) + rng.choice([100 * KIB, 256 * KIB, MIB]), len(data)) - 1
        asked = {"Range": f"bytes={len(got)}-{to}"}
        if rng.random() < 0.05:
            # The line drops coming down: what came is kept, and the rest asked for.
            c = main.connection()
            c.request("GET", name, headers=asked)
            got += c.getresponse().read(rng.randint(1, to - len(got) + 1))
            main.cut()
            faults["resumed"] += 1
            continue
        r, part = main.ask("range down", "GET", name, headers=asked, expect=(206,))
        if r.headers["Content-Range"] != f"bytes {len(got)}-{to}/{len(data)}":
            raise Wrong(f"{name}: asked {asked} and got {r.headers['Content-Range']}")
        got += part
    main.cut()
    digest = hashlib.sha256(data).hexdigest()
    if hashlib.sha256(got).hexdigest() != digest:
        raise Wrong(f"{name}: {len(data)} bytes went up and others came down")
    return name.rsplit("/", 1)[1], len(data), digest


def files_process(at, seeds, together):
    """Some files at once. One that fails does not stop the others."""
    times, wrong, done = {}, [], []
    faults = dict.fromkeys(["cut", "twice", "in chunks", "closed early", "resumed"], 0)

    def one(seed):
        try:
            done.append(one_file(at, seed, times, faults))
        except Exception as e:  # noqa: BLE001 — whatever it was, that file did not arrive
            wrong.append(f"file {seed}: {type(e).__name__}: {e}")

    with ThreadPoolExecutor(together) as pool:
        list(pool.map(one, seeds))
    return times, wrong, done, faults


def sensors_process(at, names, seed, pause, stop, out):
    """Sensors that send a reading, wait, and send another, until told to stop."""
    times, wrong, sent = {}, [], {}

    def one(name):
        rng = random.Random(f"{seed} {name}")
        client = Client(at, times)
        count = total = 0
        try:
            while not stop.is_set():
                value = rng.randint(-1000, 1000)
                client.ask("reading", "POST", "/readings", json.dumps({"sensor": name, "value": value}), expect=(204,))
                count, total = count + 1, total + value
                time.sleep(rng.uniform(0.5, 1.5) * pause)
            _, answer = client.ask("total", "GET", f"/readings/{name}")
            if json.loads(answer) != {"count": count, "sum": total}:
                raise Wrong(f"sent {count} that add up to {total}, and it has {answer!r}")
        except Exception as e:  # noqa: BLE001
            wrong.append(f"sensor {name}: {type(e).__name__}: {e}")
        client.cut()
        sent[name] = count

    threads = [threading.Thread(target=one, args=(n,)) for n in names]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    out.put((times, wrong, sum(sent.values())))


def sensors(at, a, label, during):
    """What `during` gives, with the sensors sending meanwhile, and what became of them."""
    ctx = multiprocessing.get_context("fork")
    stop, out = ctx.Event(), ctx.Queue()
    names = [f"{label}{i}" for i in range(a.sensors)]
    half = [names[::2], names[1::2]]
    ps = [ctx.Process(target=sensors_process, args=(at, n, a.seed, a.pause, stop, out)) for n in half if n]
    for p in ps:
        p.start()
    try:
        given = during()
    finally:
        stop.set()
    told = [out.get(timeout=2 * LIMIT) for _ in ps]
    for p in ps:
        p.join()
    return given, merge(t[0] for t in told), [w for t in told for w in t[1]], sum(t[2] for t in told)


def merge(many):
    all_times = {}
    for times in many:
        for kind, values in times.items():
            all_times.setdefault(kind, []).extend(values)
    return all_times


def table(times):
    print(f"  {'request':<16}{'count':>8}{'p50 ms':>10}{'p95 ms':>10}{'p99 ms':>10}{'worst ms':>10}")
    for kind, values in times.items():
        v = sorted(values)
        p = [v[min(int(len(v) * q), len(v) - 1)] * 1000 for q in (0.5, 0.95, 0.99, 1)]
        print(f"  {kind:<16}{len(v):>8}" + "".join(f"{x:>10.1f}" for x in p))


def used(pid):
    """CPU seconds of a process and the most memory it has had, where Linux tells."""
    try:
        with open(f"/proc/{pid}/stat") as f:
            fields = f.read().rsplit(")", 1)[1].split()
        with open(f"/proc/{pid}/status") as f:
            peak = next(line for line in f if line.startswith("VmHWM"))
        return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK"), int(peak.split()[1]) / KIB
    except (OSError, StopIteration):
        return None


def run(a, at, pid=None, folder=None):
    print(f"{a.files} files, {a.clients} at once; {a.sensors} sensors, one reading every {a.pause * 1000:.0f} ms each")
    _, quiet, wrong, readings = sensors(at, a, "a", lambda: time.sleep(a.quiet))

    seeds = [f"{a.seed}-{i}" for i in range(a.files)]
    n = min(a.processes, a.clients)
    shares = [a.clients // n + (i < a.clients % n) for i in range(n)]

    def files():
        with multiprocessing.get_context("fork").Pool(n) as pool:
            jobs = [pool.apply_async(files_process, (at, seeds[i::n], shares[i])) for i in range(n)]
            return [j.get() for j in jobs]

    before, start = pid and used(pid), time.perf_counter()
    told, busy, more, others = sensors(at, a, "b", files)
    took, after = time.perf_counter() - start, pid and used(pid)
    wrong += more + [w for t in told for w in t[1]]
    done = [d for t in told for d in t[2]]
    size = sum(d[1] for d in done)
    if folder:
        for name, _, digest in done:
            with open(os.path.join(folder, name), "rb") as f:
                if hashlib.file_digest(f, "sha256").hexdigest() != digest:
                    wrong.append(f"file {name}: it is another on the server's disk")
        left = [f for f in os.listdir(folder) if "." in f and f != "readings.csv"]
        if left and not wrong:
            wrong.append(f"pieces nobody joined: {left[:5]}")
        with open(os.path.join(folder, "readings.csv")) as f:
            lines = sum(1 for _ in f)
        if lines != readings + others:
            wrong.append(f"{readings + others} readings were sent and the log has {lines}")

    print("\nsensors alone")
    table(quiet)
    print("\nsensors and files")
    table(merge([busy] + [t[0] for t in told]))
    faults = {k: sum(t[3][k] for t in told) for k in told[0][3]}
    print("\nfaults      " + ", ".join(f"{v} {k}" for k, v in faults.items()))
    print(f"files       {len(done)} of {a.files} whole, {size / MIB:.0f} MiB up and down in {took:.1f} s: "
          f"{2 * size / MIB / took:.0f} MiB/s")
    print(f"readings    {readings + others}")
    if before and after:
        print(f"service     {(after[0] - before[0]) / took * 100:.0f} % of one CPU, {after[1]:.0f} MiB at most")
    for w in wrong[:20]:
        print(f"WRONG       {w}")
    print("everything arrived whole" if not wrong else f"{len(wrong)} WRONG")
    return 1 if wrong else 0


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--at", help="HOST:PORT of a depot already running, with nothing sent to it yet")
    p.add_argument("--service", default=os.path.join(HERE, "depot.zy"))
    p.add_argument("--tw", action="store_true", help="on the tree-walker")
    p.add_argument("--files", type=int, default=200)
    p.add_argument("--clients", type=int, default=32, help="files on the way at once")
    p.add_argument("--processes", type=int, default=4, help="that the clients are shared between")
    p.add_argument("--sensors", type=int, default=64)
    p.add_argument("--pause", type=float, default=0.1, help="seconds between two readings of a sensor")
    p.add_argument("--quiet", type=float, default=4, help="seconds of sensors alone, to compare with")
    p.add_argument("--seed", default="1")
    a = p.parse_args()
    if a.at:
        host, port = a.at.rsplit(":", 1)
        return run(a, (host, int(port)))
    zymbol = os.environ.get("ZYMBOL_BIN", "zymbol")
    with tempfile.TemporaryDirectory(prefix="zyload-") as folder:
        store = os.path.join(folder, "depot")
        command = [zymbol, "run"] + ["--tw"] * a.tw + [os.path.abspath(a.service), "0", "127.0.0.1", store]
        try:
            service = subprocess.Popen(command, cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True)
        except OSError as e:
            print(f"cannot start {zymbol}: {e}")
            return 2
        try:
            port = service.stdout.readline().strip()
            if not port.isdigit():
                print(f"the service did not listen: {port!r}")
                return 2
            return run(a, ("127.0.0.1", int(port)), service.pid, store)
        finally:
            service.kill()
            service.wait()


if __name__ == "__main__":
    sys.exit(main())
