# Push story: 2026-12-22 (commit 9fe4b86)

> Last reviewed commit: `9fe4b86`. The next run starts from here.
> No server code changed in this push. It is all measurement: a profiling
> script, three small tools, and the results.

## The 30-second version (say it out loud)

"After I had throughput numbers, I wanted to know *where the time goes*. So I
profiled the server on Linux two ways. **On-CPU**: `perf` samples every
thread's stack 999 times a second, which shows what burns CPU. **Off-CPU**: a
`bpftrace` script on the scheduler's `sched_switch` tracepoint records every
time a thread leaves the core and how long it stays away, which shows what
threads wait on. I drew both as flame graphs. The surprise was that **parsing
the request costs under 2%, but my path-traversal check costs about a third of
`handle_client`**. `std::filesystem::canonical` issues a `readlink` system call
for every folder in the path, so the cost depends on *how deep the server is
installed*. I confirmed that with `strace`: 14 readlinks per request from a
2-level folder, 30 from a 6-level one. The off-CPU graph also showed that the
workers aren't saturated in this setup. They're idle a third of the time,
because the load generator shares the same 4 cores. I write that down instead
of claiming a maximum throughput."

## What changed

| File | What it does |
|---|---|
| `metrics/linux_result/run_profile.sh` | One command: builds with `-g -fno-omit-frame-pointer`, starts the server in a temp folder, runs Fortio, records `perf` and then `bpftrace`, and draws 3 flame graphs with `inferno` |
| `tools/offcpu.bt` | eBPF program. It records the stack and start time when a server thread leaves the core, and adds up the time away when the thread comes back |
| `tools/fold_offcpu.py` | Converts bpftrace JSON into folded stacks (`a;b;c <µs>`) and shortens C++ names |
| `tools/summary.py` | Groups the time by thread role (workers, main, logger) and by reason (recv, cv.wait, accept, preempted), then splits `handle_client` by step |
| `profile_922f26a/` | The results: 3 SVGs, folded stacks, Fortio logs, environment, and a README that explains the findings |

## What you learned (and should be able to explain)

### Profiling concepts
- **On-CPU vs off-CPU.** A CPU profiler only sees threads that are running. A
  thread blocked in `recv` or `cv.wait` is invisible to it. A server's latency
  is usually mostly waiting, so you need both views. On-CPU answers "what is
  expensive to compute". Off-CPU answers "what am I stuck behind".
- **Reading a flame graph.** Width is time. Vertical is the call stack.
  Left-to-right order is **alphabetical, not time order**. A wide plateau is
  where the cost is.
- **Folded stacks** (`main;handle_client;is_path_safe 3003`) are the common
  format that every flame-graph tool reads. Summing a substring gives a
  percentage, which is all `summary.py` does.
- **Frame pointers.** `-fno-omit-frame-pointer` keeps `rbp` as a linked list of
  stack frames, so `perf -g` can walk the stack cheaply. At `-O2`, GCC drops
  frame pointers by default and the stacks come out broken.
- **`task-clock` at 999 Hz.** It's a software event that works in a VM with no
  hardware PMU. 999 rather than 1000 keeps sampling from lining up with
  periodic timers in the program.
- **Observer effect.** You measured throughput with no profiler too, so you
  know what the profiler costs. You also said that runs vary by a few percent
  on this VM.
- **Cross-check the total.** 6 threads should account for 6.00 thread-seconds
  per second. You got 6.08, which puts about 1% of the data in doubt. That's a
  good habit: check the measurement itself before trusting it.

### Linux / kernel
- **`sched_switch` tracepoint.** It fires on every context switch with `prev`
  (leaving the core) and `next` (taking it). `prev_state == 0` means the thread
  was still runnable, so it was **preempted** and not blocked. That's how you
  separate "waiting for a core" from "waiting for I/O".
- **eBPF / bpftrace.** It runs a small verified program inside the kernel, with
  per-thread maps (`@start[pid]`), `ustack`/`kstack`, and aggregation done in
  the kernel (`sum()`).
- **`tgid` vs `pid`.** In the kernel, `tgid` is what userspace calls the
  process ID and `pid` is the thread ID. You filter on `tgid` to get every
  thread of the server.
- **`canonical()` costs system calls.** Resolving symlinks means calling
  `readlink`/`lstat` on every component of the path. So path depth is a
  performance variable, which you'd never guess from the C++ source.
- **`recv` wait after accept.** `accept()` returns as soon as the TCP handshake
  completes. The request bytes arrive later, so the worker blocks in `recv`.
  (`TCP_DEFER_ACCEPT` is the Linux option that moves that wait into the kernel.)

### Python glue (small but real)
- `json.loads(..., object_pairs_hook=...)` keeps **duplicate keys**, because
  bpftrace prints one entry per thread with the same key. A normal `dict` would
  silently drop data. That's a subtle bug you avoided.

## Review notes (honest, so the story doesn't overclaim)

1. **The profiler-overhead table in the README has its two numbers swapped.**
   The raw files say `load_oncpu.txt` (14 s run, recorded by perf) = **25,623
   req/s** and `load_offcpu.txt` (15 s run, recorded by bpftrace) = **30,376
   req/s**. The README says the opposite. As recorded, **perf sampling cost
   more than tracing every context switch**, which is the reverse of what most
   people would expect. Either fix the table or re-run before you quote it. If
   it holds up, it's an interesting point to talk about.
2. **The fix the profile points to (where it goes in the roadmap is your call):**
   `is_path_safe` calls `fs::canonical(root_folder)` **on every request**
   (`SERVER.cpp:51`). The document root never changes, so you can resolve it
   once at startup. That removes about half of the readlinks. The other half
   (on the requested file) has to stay, because that check is the security
   control. A good interview line: "the profile told me which half of the cost
   was necessary."
3. **"37%" vs "34%".** `map_request_to_file` is 36.5% of `handle_client`, and
   `is_path_safe` alone is about 34%. The README sentence ("the path check is
   37%") gives the parent's number. That's close enough, but say "about a third".
4. **Pre-existing, minor:** `rel.string().starts_with("..")` would also reject
   a legitimate file named `..notes.txt`. Comparing the first path *component*
   (`*rel.begin() == ".."`) is the exact check.
5. **The `strace` readlink counts (14 / 30)** aren't in the committed files.
   Only the README states them. Save the command and output next to the
   profile so the claim can be reproduced.
6. Still open from last time: fd leak when the queue is full, the `stop` race,
   and `vault/` missing from the repo.
