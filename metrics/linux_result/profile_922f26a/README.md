# CPU and waiting profile at commit 922f26a (Linux)

Where the server's threads spend their time while serving `GET /` to 25
closed-loop connections. The macOS numbers in `../../mac_result/` were taken on
different hardware and are not comparable with these.

![On-CPU flame graph](oncpu.svg)
![Off-CPU flame graph](offcpu.svg)
![Off-CPU flame graph, handle_client only](offcpu_handle_client.svg)

Open an SVG directly in a browser to zoom by clicking and to search. Width is
time; left-to-right order is alphabetical and has no meaning. In the off-CPU
graphs, `[preempted...]` marks a thread that was ready to run but had no free core.

## Where thread time goes

Seconds of thread time per second of recording (1.00 = one thread, all the time).

| | On a core | Idle | Waiting in `recv` | Ready, no free core | Other |
|---|---|---|---|---|---|
| 4 workers | 0.96 | 1.39 | 1.37 | 0.31 | 0.01 |
| Main thread | 0.21 | 0.60 | - | 0.11 | 0.10 |
| Logger thread | 0.11 | 0.88 | - | 0.02 | 0.01 |

The rows add up to 6.08 for 6 threads, so about 1% is measurement error.

## What it shows

- **The path check is the largest CPU cost in `handle_client`**: 37% in this
  recording. `is_path_safe()` resolves paths with `std::filesystem::canonical`
  and `relative`, which issue one `readlink` system call per folder in the path.
- **That cost depends on where the server is installed.** Counted with `strace`:
  14 `readlink` calls per request from a folder 2 levels deep, 30 from one 6
  levels deep. This recording used a 2-level folder; four recordings from the
  6-level folder put the path check at 52%.
- **Parsing is cheap**: under 2% of `handle_client`.
- **The workers are not saturated here.** They are idle about a third of the time.
  The load generator shares the same 4 cores, so this setup does not show the
  server's maximum throughput.
- **Waiting inside `handle_client` is almost all `recv`**: the connection is
  accepted before the client's request bytes have arrived.
- **Contention on `log_mutex_` is negligible** for successful requests, which
  workers do not log.

## Profiler overhead

| | Throughput (req/s) |
|---|---|
| No profiler | 30,973 |
| On-CPU, sampling at 999 Hz | 30,376 |
| Off-CPU, tracing every context switch | 25,623 |

One run each. Runs on this virtual machine vary by several percent, so treat the
differences as rough.

## Files

- `oncpu.folded`, `offcpu.folded`: one line per distinct stack, weight in microseconds.
- `summary.txt`, `load_*.txt`, `environment.txt`: breakdown, Fortio output, machine details.

Reproduce with `sudo metrics/linux_result/run_profile.sh`.
