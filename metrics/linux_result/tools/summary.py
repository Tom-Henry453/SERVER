"""Split both folded profiles by thread role and by step of handle_client.
usage: summary.py oncpu.folded offcpu.folded <on-CPU seconds> <off-CPU seconds>
Folded weights are microseconds. Results are given in seconds of thread time per
second of recording, so 1.00 means one thread doing that the whole time."""
import sys
from collections import defaultdict

def load(path):
    for line in open(path):
        stack, us = line.rsplit(' ', 1)
        yield stack, int(us) / 1e6

def role(s):
    if 'thread_pool<LogEntry>' in s: return 'logger (1 thread)'
    if 'thread_pool<task>' in s or 'handle_client' in s: return 'workers (4 threads)'
    if ';main' in s: return 'main (1 thread)'
    return 'other'

def why(s):
    if '[preempted' in s: return 'ready, no free core'
    if 'handle_client' in s:
        if 'receive_request' in s: return 'client: recv'
        if 'try_send_all' in s: return 'client: send'
        if 'add_log' in s: return 'client: log_mutex_'
        return 'client: other'
    if 'cond_wait' in s: return 'idle: cv.wait'
    if 'accept' in s: return 'idle: accept'
    return 'other'

on, off = list(load(sys.argv[1])), list(load(sys.argv[2]))
ton, toff = float(sys.argv[3]), float(sys.argv[4])
rows = defaultdict(float)
for s, t in on: rows[role(s), 'running on a core'] += t / ton
for s, t in off: rows[role(s), why(s)] += t / toff
for (r, w), v in sorted(rows.items(), key=lambda kv: (kv[0][0], -kv[1])):
    if v >= 0.005: print(f'{r:22s} {w:22s} {v:5.2f}')
print(f'{"sum (6 threads)":45s} {sum(rows.values()):5.2f}')

total = sum(t for _, t in on)
hc = [(s, t) for s, t in on if 'handle_client' in s]
inside = sum(t for _, t in hc)
print(f'\nhandle_client is {100*inside/total:.1f}% of on-CPU time. Inside it:')
for step in ('map_request_to_file', 'try_send_all', 'open_file', '__close',
             'receive_request', 'parse_request', 'build_http_response'):
    v = sum(t for s, t in hc if step in s)
    print(f'  {step:22s} {100*v/inside:5.1f}%')
