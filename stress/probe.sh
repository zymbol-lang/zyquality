#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# One run of a probe, in N copies at once, and one line about it.
# Usage: probe.sh NAME COPIES ENGINE FILE [VAR=value ...]
#   ENGINE is --vm or --tw; FILE is under probes/; each copy is stopped after $PT s (300).
#   WRAP, when set, goes before each copy: `systemd-run --user --scope -q -p MemoryMax=1G …`
#   puts it in a cgroup of its own, where the kernel kills at the limit.
name=$1 n=$2 eng=$3 file=$4; shift 4
pt=${PT:-300}
oom0=$(awk '/^oom_kill /{print $2}' /proc/vmstat)
wd0=$(cat watchdog.log 2>/dev/null | wc -l)
sf0=$(awk '/^SwapFree/{print int($2/1024)}' /proc/meminfo)
( end=$(( $(date +%s) + pt + 30 ))
  while [ "$(date +%s)" -lt "$end" ]; do
    awk '/^MemAvailable/{a=int($2/1024)} /^SwapFree/{s=int($2/1024)} END{print a, s}' /proc/meminfo
    timeout 0.5 tail -f /dev/null
  done ) > "mon_$name.log" & mp=$!
start=$(date +%s); pids=()
for i in $(seq 1 "$n"); do
  env "$@" ${WRAP:-} timeout "$pt" ./zyoom run "$eng" "$PROBES/$file" > "out_${name}_$i.log" 2>&1 & pids+=($!)
done
rcs=""; for p in "${pids[@]}"; do wait "$p"; rcs+="$? "; done
kill "$mp" 2>/dev/null
caught=$(grep -l 'caught' out_"${name}"_*.log 2>/dev/null | wc -l)
read -r ma ms < <(awk 'NR==1||$1<a{a=$1} NR==1||$2<s{s=$2} END{print a, s}' "mon_$name.log")
ooms=$(( $(awk '/^oom_kill /{print $2}' /proc/vmstat) - oom0 ))
wd=$(( $(cat watchdog.log 2>/dev/null | wc -l) - wd0 ))
printf "%-18s rc=[%s] caught=%d/%d %3ss oom_kills=%d min_avail=%5dMiB min_swapfree=%5dMiB swap_pushed=%5dMiB%s\n" \
  "$name" "${rcs% }" "$caught" "$n" $(( $(date +%s) - start )) \
  "$ooms" "$ma" "$ms" $(( sf0 - ms )) "$( [ "$wd" -gt 0 ] && echo "  WATCHDOG×$wd")"
# one row for run.sh's verdict: group name rcs caught copies oom_kills watchdog
printf "%s\t%s\t%s\t%d\t%d\t%d\t%d\n" "${GROUP:--}" "$name" "${rcs% }" "$caught" "$n" "$ooms" "$wd" >> results.tsv
sed 's/\x1b\[[0-9;]*m//g' "out_${name}_1.log" | grep -E 'caught|error|built|released' | head -2 | cut -c1-170 | sed 's/^/    /'
