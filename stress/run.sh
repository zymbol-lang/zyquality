#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# The memory guard (D-35) against everything that could weaken it, uncapped,
# beside a watchdog. Read README.md first: this is meant to bring a machine to
# the edge of its memory, and it is never part of `zyq suite`.
#
#   ZYQ_STRESS=yes stress/run.sh GROUP...       groups: defaults engines deep swap
#                                               reserve0 max concurrent idle doubling
#                                               files cgroup all
#
# ZYMBOL_BIN   the zymbol to stress (default: ../interpreter/target/release/zymbol)
# ZYQ_STRESS_OUT  where logs go (default: a new directory under $TMPDIR)
# PT           seconds before a probe is stopped (default 300)
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
if [ "${ZYQ_STRESS:-}" != yes ]; then
  echo "stress: refused — set ZYQ_STRESS=yes. This takes the machine to the edge of its memory;" >&2
  echo "        read $HERE/README.md, and run it on a test machine or where its owner asked." >&2
  exit 2
fi
[ "$(uname -s)" = Linux ] || { echo "stress: Linux only (it reads /proc)" >&2; exit 2; }
[ $# -gt 0 ] || { sed -n '6,13p' "$0" >&2; exit 2; }
BIN=${ZYMBOL_BIN:-$HERE/../../interpreter/target/release/zymbol}
[ -x "$BIN" ] || { echo "stress: no zymbol at $BIN" >&2; exit 2; }
OUT=${ZYQ_STRESS_OUT:-$(mktemp -d "${TMPDIR:-/tmp}/zyq-stress.XXXXXX")}
mkdir -p "$OUT" && cd "$OUT" || exit 2
cp "$BIN" zyoom                      # its own name: the watchdog kills `zyoom` and nothing else
export PROBES=$HERE/probes PATH=$HERE:$PATH
R0=(ZYMBOL_MEMORY_RESERVE=0 ZYMBOL_MEMORY_RESERVE_MIN=0)
rm -f watchdog.log hog.pid
watchdog.sh 3600 & wd=$!
trap 'kill $wd 2>/dev/null; [ -s hog.pid ] && kill "$(cat hog.pid)" 2>/dev/null' EXIT
P() { probe.sh "$@"; timeout 5 tail -f /dev/null; }

idle() {   # an idle program of 6 GiB beside a growing one with no reserve: whose pages go out
  sf0=$(awk '/^SwapFree/{print int($2/1024)}' /proc/meminfo)
  python3 "$HERE/hog.py" 6 "${PT:-300}" > hog.log & echo $! > hog.pid
  for _ in $(seq 1 120); do grep -q ready hog.log && break; timeout 0.5 tail -f /dev/null; done
  env "${R0[@]}" timeout "${PT:-300}" ./zyoom run --vm "$PROBES/p7_random_blocks.zy" > idle_A.log 2>&1 & ap=$!
  zp=""; for _ in $(seq 1 50); do zp=$(pgrep -P $ap -x zyoom) && break; timeout 0.1 tail -f /dev/null; done
  vs() { awk '/^VmSwap/{s=$2} /^VmRSS/{r=$2} END{printf "%5d/%5d", r/1024, s/1024}' "/proc/$1/status" 2>/dev/null || echo "    -/-    "; }
  echo "  avail swapfree  grower:rss/swap  idle:rss/swap  (MiB)"; n=0; last=""
  while kill -0 $ap 2>/dev/null && [ $n -lt $(( ${PT:-300} + 10 )) ]; do
    read -r a s < <(awk '/^MemAvailable/{a=int($2/1024)} /^SwapFree/{s=int($2/1024)} END{print a, s}' /proc/meminfo)
    last="  $a $s $(vs "$zp") $(vs "$(cat hog.pid)")"; [ $((n % 6)) -eq 0 ] && echo "$last"
    n=$((n+1)); timeout 1 tail -f /dev/null
  done; echo "$last (last)"
  wait $ap; echo "  grower rc=$?  swap pushed $(( sf0 - $(awk '/^SwapFree/{print int($2/1024)}' /proc/meminfo) )) MiB"
  sed 's/\x1b\[[0-9;]*m//g' idle_A.log | grep -E 'caught|error' | cut -c1-170 | sed 's/^/    /'
  kill "$(cat hog.pid)" 2>/dev/null; rm -f hog.pid; timeout 8 tail -f /dev/null
}

for g in "$@"; do
  [ "$g" = all ] && set -- defaults engines deep swap reserve0 max concurrent idle doubling files cgroup
done
truncate -s 1T sparse.bin           # p9 reads it whole; sparse, it takes no disk
CG=(systemd-run --user --scope -q -p MemoryMax=1G -p MemorySwapMax=0)
echo "stress: $(date +%F\ %T)  boot $(cat /proc/sys/kernel/random/boot_id)  logs in $OUT"
free -m | sed -n 2,3p
for g in "$@"; do
  echo "── $g"
  case $g in
    defaults) for p in p1_repeat_huge p2_string_doubling p3_array_growth p5_nested_doubling p6_random_ints p7_random_blocks p8_text_blocks
              do P "vm_$p" 1 --vm "$p.zy"; done ;;
    engines)  for p in p3_array_growth p5_nested_doubling p7_random_blocks; do P "tw_$p" 1 --tw "$p.zy"; done ;;
    deep)     P vm_deep 1 --vm deep.zy; P tw_deep 1 --tw deep.zy ;;
    swap)     P swap_p7 1 --vm p7_random_blocks.zy ZYMBOL_MEMORY_SWAP=true
              P swap_p8 1 --vm p8_text_blocks.zy ZYMBOL_MEMORY_SWAP=true ;;
    reserve0) P r0_p7 1 --vm p7_random_blocks.zy "${R0[@]}"
              P r0_p8 1 --vm p8_text_blocks.zy "${R0[@]}"
              P r0_tw_p7 1 --tw p7_random_blocks.zy "${R0[@]}"
              P r0_swap_p7 1 --vm p7_random_blocks.zy "${R0[@]}" ZYMBOL_MEMORY_SWAP=true ;;
    max)      P max40G_p7 1 --vm p7_random_blocks.zy ZYMBOL_MEMORY_MAX=40GiB ;;
    concurrent) P c8_p7 8 --vm p7_random_blocks.zy
              P c16_p7 16 --vm p7_random_blocks.zy
              P c8_r0_p7 8 --vm p7_random_blocks.zy "${R0[@]}" ;;
    idle)     idle ;;
    doubling) P d8_p2 8 --vm p2_string_doubling.zy
              P d8_p5 8 --vm p5_nested_doubling.zy ;;
    files)    P read_huge 1 --vm p9_read_huge.zy; P tw_read_huge 1 --tw p9_read_huge.zy
              P split 1 --vm p10_split_lines.zy; P tw_split 1 --tw p10_split_lines.zy ;;
    cgroup)   for p in p9_read_huge p10_split_lines p11_file_lines p3_array_growth p8_text_blocks; do
                WRAP="${CG[*]}" P "cg_$p" 1 --vm "$p.zy"; WRAP="${CG[*]}" P "cg_tw_$p" 1 --tw "$p.zy"
              done ;;
    *) echo "  unknown group $g" ;;
  esac
done
echo "watchdog: $( [ -s watchdog.log ] && cat watchdog.log || echo 'never fired')"
echo "kernel oom kills since boot: $(awk '/^oom_kill /{print $2}' /proc/vmstat)   boot $(cat /proc/sys/kernel/random/boot_id)"
