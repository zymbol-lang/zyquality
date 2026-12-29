# load/ — traffic against a service written in Zymbol

`depot.zy` is a small service over `std/web`: files come up in pieces and go down
in ranges, while sensors send readings that it adds up. `load.py` is its clients,
and Python's standard library is all it needs.

```bash
load/load.py                                  # starts the service; about 20 seconds
load/load.py --tw                             # on the tree-walker
load/load.py --files 1000 --clients 100       # more of it
zymbol run load/depot.zy 8090 0.0.0.0         # on one machine…
load/load.py --at 192.168.1.20:8090           # …and the clients on another
```

`ZYMBOL_BIN` picks the binary.

**What it decides.** Whether everything arrived as it left: the SHA-256 of each
file after going up and coming down, and on the server's disk when it is this
machine's; each reading counted once. Exit 0, or 1 and what was wrong. The clients
misbehave on purpose: pieces out of order, cut half way, sent twice, in chunks; a
file closed before it is whole; a download cut and resumed. Sizes and faults come
from `--seed`.

**What it only tells.** MiB a second and how long each kind of request waited, the
sensors first alone and then beside the files: the program is one thread, so what
one request takes is what the others wait. It is time measured on one machine, so
nothing is held to it, and it is not in `suites.toml`.

`--at` wants a service just started: the sensors' totals begin at zero.
