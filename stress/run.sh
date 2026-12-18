#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# The memory guard (D-35) against everything that could weaken it, uncapped,
# beside a watchdog. Read README.md first: this is meant to bring a machine to
# the edge of its memory, and it is never part of `zyq suite`.
#
#   ZYQ_STRESS=yes stress/run.sh GROUP...       groups: defaults engines deep swap
#                                               reserve0 max concurrent idle doubling
#                                               files cgroup admin all
#
# ZYMBOL_BIN   the zymbol to stress (default: ../interpreter/target/release/zymbol)
# ZYQ_STRESS_OUT  where logs go (default: a new directory under $TMPDIR)
# PT           seconds before a probe is stopped (default 300)
# ZYQ_STRESS_CG   the command that puts a probe in a cgroup of 1 GiB (default:
#              systemd-run --user --scope …; a GitHub runner has no user manager)
#
# Exit status: 0 when no probe failed, 1 when one did (the verdict at the end
# says which), 2 when it could not run.
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
if [ "${ZYQ_STRESS:-}" != yes ]; then
  echo "stress: refused — set ZYQ_STRESS=yes. This takes the machine to the edge of its memory;" >&2
  echo "        read $HERE/README.md, and run it on a test machine or where its owner asked." >&2
  exit 2
fi
[ "$(uname -s)" = Linux ] || { echo "stress: Linux only (it reads /proc)" >&2; exit 2; }
[ $# -gt 0 ] || { sed -n '6,17p' "$0" >&2; exit 2; }
BIN=${ZYMBOL_BIN:-$HERE/../../interpreter/target/release/zymbol}
[ -x "$BIN" ] || { echo "stress: no zymbol at $BIN" >&2; exit 2; }
OUT=${ZYQ_STRESS_OUT:-$(mktemp -d "${TMPDIR:-/tmp}/zyq-stress.XXXXXX")}
mkdir -p "$OUT" && cd "$OUT" || exit 2
cp "$BIN" zyoom                      # its own name: the watchdog kills `zyoom` and nothing else
export PROBES=$HERE/probes PATH=$HERE:$PATH
R0=(ZYMBOL_MEMORY_RESERVE=0 ZYMBOL_MEMORY_RESERVE_MIN=0)
rm -f watchdog.log hog.pid results.tsv
watchdog.sh 21600 & wd=$!           # the trap below ends it with the run
ADMIN_FILE=/etc/zymbol/zymbol.toml ADMIN_SET=""
trap 'kill $wd 2>/dev/null; [ -s hog.pid ] && kill "$(cat hog.pid)" 2>/dev/null
      [ -n "$ADMIN_SET" ] && sudo -n rm -rf /etc/zymbol' EXIT
P() { probe.sh "$@"; timeout 5 tail -f /dev/null; }

idle() {   # an idle program of 6 GiB beside a growing one with no reserve: whose pages go out
  sf0=$(awk '/^SwapFree/{print int($2/1024)}' /proc/meminfo)
  oom0=$(awk '/^oom_kill /{print $2}' /proc/vmstat); wd0=$(cat watchdog.log 2>/dev/null | wc -l)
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
  wait $ap; rc=$?
  printf "idle\tidle_r0_grower\t%s\t%d\t1\t%d\t%d\n" "$rc" "$(grep -c caught idle_A.log)" \
    $(( $(awk '/^oom_kill /{print $2}' /proc/vmstat) - oom0 )) $(( $(cat watchdog.log 2>/dev/null | wc -l) - wd0 )) >> results.tsv
  echo "  grower rc=$rc  swap pushed $(( sf0 - $(awk '/^SwapFree/{print int($2/1024)}' /proc/meminfo) )) MiB"
  sed 's/\x1b\[[0-9;]*m//g' idle_A.log | grep -E 'caught|error' | cut -c1-170 | sed 's/^/    /'
  kill "$(cat hog.pid)" 2>/dev/null; rm -f hog.pid; timeout 8 tail -f /dev/null
}

admin() {   # the administrator's file (M-4): under it, the user only tightens
  if ! sudo -n true 2>/dev/null; then
    echo "  skipped: writing $ADMIN_FILE needs root without a password"; return
  fi
  if [ -e "$ADMIN_FILE" ]; then
    echo "  skipped: $ADMIN_FILE exists, and this never overwrites an administrator's file"; return
  fi
  sudo -n mkdir -p /etc/zymbol && ADMIN_SET=1
  adm() { printf '%s\n' "$@" | sudo -n tee "$ADMIN_FILE" > /dev/null; }
  check() {   # NAME EXPECTED ACTUAL
    if [ "$2" = "$3" ]; then printf "%-18s ok      %s\n" "$1" "$3"; v=ok
    else printf "%-18s FAILED  expected %s, got %s\n" "$1" "$2" "$3"; v=FAILED; fi
    printf "admin\t%s\tcheck:%s\t0\t0\t0\t0\n" "$1" "$v" >> results.tsv
  }
  reserve() { env "$@" ./zyoom run --vm "$PROBES/p12_reserve.zy" 2>&1 | tail -1; }
  adm '[memory]' 'reserve = "2GiB"'
  check admin_reserve     2147483648 "$(reserve)"
  check admin_looser_env  2147483648 "$(reserve ZYMBOL_MEMORY_RESERVE=0 ZYMBOL_MEMORY_RESERVE_MIN=0)"
  check admin_tighter_env 3221225472 "$(reserve ZYMBOL_MEMORY_RESERVE=3GiB)"
  mkdir -p xdg/zymbol && printf '[memory]\nreserve = "0B"\nreserve_min = "0B"\n' > xdg/zymbol/zymbol.toml
  check admin_looser_user 2147483648 "$(reserve XDG_CONFIG_HOME="$PWD/xdg")"
  adm '[memory]' 'max = "1GiB"'
  P admin_max 1 --vm p3_array_growth.zy ZYMBOL_MEMORY_MAX=40GiB
  check admin_max_wins    yes "$(grep -q "limit of 1 GiB" out_admin_max_1.log && echo yes || echo no)"
  adm '[memory]' 'colour = "blue"'
  ./zyoom run --vm "$PROBES/p12_reserve.zy" > out_admin_unreadable.log 2>&1
  check admin_unreadable  2 "$?"
  sudo -n rm -rf /etc/zymbol && ADMIN_SET=""
}

verdict() {   # every row of results.tsv: FAILED, KNOWN (a limit MEMORY_LIMITS.md § 4 accepts:
              # no reserve — the groups reserve0 and doubling, and any probe named r0_ — or fine
  [ -s results.tsv ] || { echo "verdict: no probe ran"; return 2; }
  awk -F'\t' '
    { why = "" }
    $3 ~ /^check:FAILED/                                   { why = " the check did not hold" }
    $6 > 0                                                 { why = why " the kernel killed " $6 }
    $7 > 0 && $1 != "reserve0" && $1 != "doubling" && $2 !~ /(^|_)r0_/ { why = why " the watchdog fired" }
    $3 !~ /^check:/ && $7 == 0 { n = split($3, r, " "); for (i = 1; i <= n; i++)
        if (r[i] != 0 && r[i] != 1 && r[i] != 124) { why = why " status " r[i]; break } }
    why != ""                     { printf "  FAILED  %-18s%s\n", $2, why; bad++; next }
    $7 > 0                        { printf "  KNOWN   %-18s the watchdog fired: %s, reserve 0 or doubling, MEMORY_LIMITS.md § 4\n", $2, $1; known++; next }
    $3 ~ /124/                    { printf "  SLOW    %-18s PT ran out before it ended\n", $2; slow++ }
    { all++ }
    END { printf "verdict: %d probe(s) and checks, %d failed, %d known, %d slow\n", all + bad + known, bad, known, slow
          exit bad > 0 }' results.tsv
}

groups=()                           # `all` is every group but admin, which needs root
for g in "$@"; do
  if [ "$g" = all ]; then groups+=(defaults engines deep swap reserve0 max concurrent idle doubling files cgroup)
  else groups+=("$g"); fi
done
set -- "${groups[@]}"
truncate -s 1T sparse.bin           # p9 reads it whole; sparse, it takes no disk
read -r -a CG <<< "${ZYQ_STRESS_CG:-systemd-run --user --scope -q -p MemoryMax=1G -p MemorySwapMax=0}"
echo "stress: $(date +%F\ %T)  boot $(cat /proc/sys/kernel/random/boot_id)  logs in $OUT"
free -m | sed -n 2,3p
for g in "$@"; do
  echo "── $g"; export GROUP=$g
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
    admin)    admin ;;
    *) echo "  unknown group $g" ;;
  esac
done
echo "watchdog: $( [ -s watchdog.log ] && cat watchdog.log || echo 'never fired')"
echo "kernel oom kills since boot: $(awk '/^oom_kill /{print $2}' /proc/vmstat)   boot $(cat /proc/sys/kernel/random/boot_id)"
verdict
