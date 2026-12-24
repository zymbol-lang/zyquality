#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# The safety net, not the test. It kills the probes — processes named exactly
# `zyoom`, and the hog whose pid is in hog.pid — when the machine is about to run
# out: under 150 MiB available for 3 s, or under 512 MiB of free swap. Any line
# it writes to watchdog.log means the guard FAILED that run.
# The swap is watched only on a machine that has 1 GiB of it or more: with none
# (a GitHub runner may have none), "under 512 MiB free" holds from the start,
# and every probe would be killed before it began.
# Usage: watchdog.sh SECONDS   (it ends by itself)
end=$(( $(date +%s) + ${1:-600} )); low=0
swap_floor=512
[ "$(awk '/^SwapTotal/{print int($2/1024)}' /proc/meminfo)" -ge 1024 ] || swap_floor=-1
while [ "$(date +%s)" -lt "$end" ]; do
  read -r a s < <(awk '/^MemAvailable/{a=int($2/1024)} /^SwapFree/{s=int($2/1024)} END{print a, s}' /proc/meminfo)
  if [ "$a" -lt 150 ]; then low=$((low+1)); else low=0; fi
  if [ "$low" -ge 15 ] || [ "$s" -lt "$swap_floor" ]; then
    echo "$(date +%T) WATCHDOG avail=${a}MiB swapfree=${s}MiB: killing the probes" >> watchdog.log
    pkill -KILL -x zyoom
    [ -s hog.pid ] && kill -KILL "$(cat hog.pid)" 2>/dev/null
    low=0
  fi
  timeout 0.2 tail -f /dev/null
done
