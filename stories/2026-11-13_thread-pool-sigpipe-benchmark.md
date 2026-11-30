# Push story: 2026-11-13 (commits 83fb629 → 922f26a)

> Last reviewed commit: `922f26a`. The next run starts from here.

## The 30-second version (say it out loud)

"I replaced one-thread-per-connection with a **bounded thread pool** I wrote
myself: a mutex, a condition variable, a queue, and C++20 concepts so the same
pool runs both request tasks and log records. Then I load-tested it at 200
connections and **the server died with no error message**. Exit code 141. I
worked out that 141 = 128 + 13, which is SIGPIPE. I traced it to one specific
race: a client that resets *while waiting in my queue*, before `accept()`. My
per-socket `SO_NOSIGPIPE` fails with EINVAL on that socket, but the request
bytes are still readable, so I parsed a valid request and wrote to a dead
peer. I fixed it by ignoring SIGPIPE for the whole process and treating EPIPE
as an ordinary error. I also replaced the bare `send()` with a loop that
handles short writes and has a deadline. Then I benchmarked it properly:
around 28k req/s, flat from 25 connections up, latency growing linearly.
That's Little's Law, and it holds on every row of the table."

## What changed, commit by commit

| Commit | What you did | Why it matters |
|---|---|---|
| `83fb629` | Cleanup after moving from Windows to macOS. Dropped `loadtest.py`, the Windows VS Code task and dead HTML/CSS | Housekeeping, nothing to tell in an interview |
| `c09c943` | **Thread pool** (`thread_pool.hh`), whole-request deadline, `CONFIGS.hh`/`configs.hh` merged | Roadmap task A6, plus the second half of A5 |
| `9607dd3` | **SIGPIPE fix**, `try_send_all` + `send_response`, body-deadline bug fix, `FIXED.md` | Your best debugging story so far |
| `922f26a` | Fortio baseline (27 runs, 1–800 connections) + `loadtest.cpp` (Boost.Asio coroutines) | Turns "it's fast" into actual numbers |

## What you learned (and should be able to explain)

### Concurrency / C++
- **Mutex + condition_variable worker loop.** `cv.wait(lock, predicate)`
  guards against spurious wakeups. It unlocks while asleep and relocks on wake.
  You pop the item, then **unlock before running it**, so other workers aren't
  blocked behind a slow request.
- **Bounded queue with drop policy.** When the queue is full, `enqueue` refuses
  the item and counts it in an atomic `dropped`. This is backpressure: memory
  stays bounded during a burst.
- **C++20 concepts.** `concept Callable = requires(Item& i){ i(); };`, then
  `template<typename Item> requires Callable<Item>`. A wrong type now fails
  at compile time with a readable error.
- **`std::move_only_function` (C++23)** with a fallback to `std::function`
  chosen by the feature-test macro `__cpp_lib_move_only_function`. You also
  noted the catch: `std::function` needs copyable callables.
- **No type erasure for plain data.** `LogEntry` is a struct with
  `operator()`, so `thread_pool<LogEntry>` stores it directly with no heap
  allocation. `task` wraps arbitrary closures. One template serves both.
- **Member declaration order.** `workers` is declared last so it is destroyed
  first. `jthread` joins in its destructor while the mutex and queue still exist.
- **`std::jthread`** joins automatically. No `detach()`, so threads no longer
  run on unsupervised.

### Linux / sockets
- **Exit status 128 + N means the process was killed by signal N.**
  141 → 13 → SIGPIPE.
- **SIGPIPE's default action terminates the process.** `signal(SIGPIPE, SIG_IGN)`
  turns it into `send()` returning -1 with `errno == EPIPE`. This setting is
  process-wide, so it can't fail on one connection the way `SO_NOSIGPIPE` did.
  It's also portable (`SO_NOSIGPIPE` doesn't exist on Linux).
- **`send()` can return a partial count.** A short write is normal, and that's
  why `try_send_all` loops on `offset`. `EINTR`/`EAGAIN` mean retry; anything
  else means the peer is gone.
- **Two timer layers.** `SO_RCVTIMEO`/`SO_SNDTIMEO` bound *one* syscall. A
  `steady_clock` deadline bounds the *whole* request or response. Without the
  deadline, a slowloris client dripping a byte every 2.9 s holds a worker
  forever.
- **Measure from a fixed start time.** The body loop checked `now - now`, so it
  could never expire. The fix measures from `start_time`, and headers and body
  now share one deadline.
- **`listen()` backlog is clamped by the OS** (`kern.ipc.somaxconn` = 128 on
  macOS). You showed that by experiment: the error rate followed the backlog
  size. Lesson: a benchmark error isn't automatically a server bug.
- **A successful `send()` means the kernel took the bytes, not that the client
  received them.**

### Performance
- **Little's Law:** concurrency = throughput × latency. Once 4 workers are
  saturated, adding clients only adds queueing time. Your table shows exactly
  that (1.8 → 3.6 → 7.2 → 14.4 → 28.3 ms as connections double).
- **Benchmark hygiene:** median of 3 runs, spread reported, environment
  recorded (power mode changed results by a third), reproduce script included.
- **Cross-checking the load generator.** `loadtest.cpp` (Asio coroutines,
  `co_await`) agrees with Fortio within 3–10%. It also separates client-side
  errors (EMFILE, EADDRNOTAVAIL) from server errors, so you don't blame the
  server when the tester has run out of file descriptors or ports.

## Review notes (honest, so the story doesn't overclaim)

Builds clean on Linux (g++, C++23). Smoke test: `GET /` → 200 (2543 bytes),
`POST /` → 404, `/../../etc/passwd` → 404.

1. **fd leak when the worker queue is full.** You already list this in
   FIXED.md. `enqueue` returns `void`, so `main` can't tell that the task was
   dropped, and `client_fd` is never closed. A `bool` return would let the
   caller `close()` it (or send a 503).
2. **Shutdown race.** Also listed. `stop` is stored without holding `mtx`. A
   worker can evaluate the predicate as false, get preempted, then miss
   `notify_all` and sleep forever. Store `stop` under the lock. That fix
   belongs to F3 (graceful shutdown).
3. **Thread pool shutdown drops nothing but doesn't drain-limit.** Workers
   finish the whole queue (`queue.empty() && stop`) before exiting. That's fine
   now, but it's worth a decision at F3.
4. **The logging pool is only half used.** `main` sends accept logs through
   `log_queue`, but `handle_client` still calls `logs.add_log` directly from
   worker threads. That's safe because the Logger holds a mutex, but workers
   still block on file I/O. Decide which path wins.
5. **Magic error numbers.** `unexpected(11/12/13)` are matched to strings in
   `Logger::ERRORS` by hand. An `enum class` would make them self-documenting,
   which suits the R1 split.
6. **Minor:** the commented-out `configure_socket` block and the
   `BLOCK_SIG_PIPE` define are dead code now. Clean them up in R1.
7. **Repo note:** `.claude/CLAUDE.md` points at `vault/00_ROADMAP.md`, but
   there's no `vault/` in the repo. Push it if it exists locally.
