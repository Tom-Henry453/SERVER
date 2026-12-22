#!/bin/bash
# Record an on-CPU and an off-CPU profile of the server under load, and draw both
# as flame graphs. Linux only; needs root (kernel stacks and eBPF).
#
# needs: g++ 13+, perf, bpftrace, fortio, inferno (cargo install inferno)
# run:   sudo metrics/linux_result/run_profile.sh [output dir]
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/../.." && pwd); TOOLS=$ROOT/metrics/linux_result/tools
OUT=${1:-$ROOT/metrics/linux_result/profile_$(git -C "$ROOT" rev-parse --short HEAD)}
PERF=${PERF:-perf}; URL=http://127.0.0.1:4221/; CONNS=25; ON=12; OFF=12
mkdir -p "$OUT"; WORK=$(mktemp -d); SRV=
trap '[ -n "$SRV" ] && kill "$SRV" 2>/dev/null; rm -rf "$WORK"' EXIT

# Same -O2 as the benchmark build, plus symbols and frame pointers for stack walking.
g++ -std=c++23 -O2 -g -fno-omit-frame-pointer -pthread -I"$ROOT" "$ROOT/SERVER.cpp" -o "$WORK/server_prof"
cp -r "$ROOT/Resources" "$WORK/"; cd "$WORK"          # Logs.txt goes to the temp folder
./server_prof > /dev/null 2>&1 & SRV=$!
sleep 1; curl -sf -o /dev/null "$URL"

load() { fortio load -qps 0 -c $CONNS -t "$1" -keepalive=false -r 0.0001 -loglevel Critical "$URL" > "$OUT/load_$2.txt" 2>&1; }

load 8s no_profiler
load $((ON + 2))s oncpu & L=$!; sleep 1
$PERF record -e task-clock -F 999 -g -p $SRV -o perf.data -- sleep $ON > /dev/null 2>&1; wait $L
load $((OFF + 3))s offcpu & L=$!; sleep 1
BPFTRACE_MAX_MAP_KEYS=100000 bpftrace -f json "$TOOLS/offcpu.bt" $SRV $OFF > offcpu.json 2> offcpu.err; wait $L

# task-clock weights are nanoseconds; both folded files are written in microseconds.
$PERF script -i perf.data 2> /dev/null | inferno-collapse-perf --kernel |
  sed 's/\[abi:cxx11\]//g' | awk '{n=$NF; sub(/ [0-9]+$/, ""); printf "%s %d\n", $0, n/1000}' > "$OUT/oncpu.folded"
python3 "$TOOLS/fold_offcpu.py" offcpu.json > "$OUT/offcpu.folded"
grep ';handle_client' "$OUT/offcpu.folded" | sed 's/^.*;handle_client/handle_client/' > hc.folded

draw() { inferno-flamegraph --countname us --width 1400 "$@"; }
draw --title "On-CPU: where the server spends CPU time" "$OUT/oncpu.folded" > "$OUT/oncpu.svg"
draw --colors blue --title "Off-CPU: where all 6 threads wait" "$OUT/offcpu.folded" > "$OUT/offcpu.svg"
draw --colors blue --title "Off-CPU inside handle_client: waiting that a client pays for" hc.folded > "$OUT/offcpu_handle_client.svg"

python3 "$TOOLS/summary.py" "$OUT/oncpu.folded" "$OUT/offcpu.folded" $ON $OFF | tee "$OUT/summary.txt"
{ echo "commit=$(git -C "$ROOT" rev-parse --short HEAD)"; echo "date=$(date '+%F %T')"
  echo "kernel=$(uname -r)"; echo "cpu=$(grep -m1 'model name' /proc/cpuinfo | cut -d: -f2 | xargs), $(nproc) cores (virtual machine)"
  echo "compiler=$(g++ --version | head -1)"; echo "perf=$($PERF --version)"; echo "bpftrace=$(bpftrace --version)"
  echo "fortio=$(fortio version)"; echo "load=closed loop, $CONNS connections, keep-alive off, GET /"
  echo "recording=on-CPU ${ON}s at 999 Hz (task-clock), off-CPU ${OFF}s (every context switch)"; } > "$OUT/environment.txt"
