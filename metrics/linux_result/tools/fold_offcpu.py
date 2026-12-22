"""Turn offcpu.bt JSON into folded stacks: root;...;leaf <microseconds>.
usage: fold_offcpu.py offcpu.json > offcpu.folded"""
import json, re, sys
from collections import Counter
FRAME = re.compile(r'^\s*[0-9a-f]+ (.+?)(?:\+\d+)?(?: \((\S+)\))?$')
SKIP = ('bpf_trace_run', '_einittext', 'bpf_prog_')          # the tracer's own frames

def short(name):
    """Drop the argument list, keep the function name."""
    name = name.replace('std::filesystem::__cxx11::', 'std::filesystem::').replace('[abi:cxx11]', '')
    depth, out = 0, []
    for i, ch in enumerate(name):
        if ch == '(' and depth == 0 and not name.startswith('(anonymous', i) and not name.startswith('()', i):
            break
        depth += (ch == '<') - (ch == '>' and name[i-1:i] != '-')
        out.append(ch)
    return ''.join(out).replace(';', ':').strip() or name

def frames(text, suffix):
    out = []
    for line in text.split('\n'):
        m = FRAME.match(line)
        if not m or m[1].startswith(SKIP):
            continue
        name = '[unknown]' if m[1].startswith('0x') else short(m[1])
        out.append(name + suffix)
    return out[::-1]

class Pairs(list):
    def items(self): return iter(self)
    def __getitem__(self, k): return next(v for kk, v in self if kk == k)
    def __contains__(self, k): return any(kk == k for kk, _ in self)

total = Counter(); lost = 0
for line in open(sys.argv[1]):
    if not line.startswith('{'): continue
    # keep duplicate keys: bpftrace emits one entry per thread, and four workers
    # blocked in the same place print the same key
    d = json.loads(line, object_pairs_hook=Pairs)
    if d['type'] != 'map' or '@off_us' not in d['data']: 
        if d['type'] == 'map': print(d['data'], file=sys.stderr)
        continue
    for key, us in d['data']['@off_us'].items():
        kind, rest = key.split(',', 1)
        user, _, kern = rest.partition('\n,')
        u, k = frames(user, ''), frames(kern, '_[k]')
        if not u: lost += us
        tag = ['[preempted: waiting for a core]'] if kind == '0' else []
        total[';'.join(['server_prof'] + (u or ['[user stack lost]']) + k + tag)] += us
for s, us in sorted(total.items()): print(s, us)
print(f'total {sum(total.values())/1e6:.1f} s, user stack lost {lost/1e6:.2f} s', file=sys.stderr)
