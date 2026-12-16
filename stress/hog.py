# SPDX-License-Identifier: AGPL-3.0-only
"""An idle program beside the probes: holds N GiB of touched memory and sits
still, so the kernel has something cold to write out. Usage: hog.py GIB SECONDS"""
import os
import sys
import time

n = int(sys.argv[1]) << 30
b = bytearray(n)
for i in range(0, n, 4096):
    b[i] = 1
print("hog ready", os.getpid(), flush=True)
time.sleep(int(sys.argv[2]) if len(sys.argv) > 2 else 600)
