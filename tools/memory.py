#!/usr/bin/env python3
"""memory: find's peak memory held as the tree grows, on both tiers.

    python3 -I tools/memory.py [--bin-root target] [--tiers native,release] [--work DIR] [--keep] [--half]
    python3 -I tools/memory.py --self-test

Own code. Each row runs `BIN-ROOT/TIER/find` over a tree from tools/mktree at two sizes and reads the peak
resident memory of each run; the row holds when the peak grows by no more than its bound from the small tree to
the large one, and both runs end 0 with the number of output records the tree holds. A walk that keeps nothing
per entry past the entry grows only by what it must hold at once (the deepest path, the listings on it), so the
growth, not the absolute peak, is gated: it is the same on every host and needs no line from another program.

  row             command                              small                large                 bound
  mem-flat-walk   find T                               large 19,999 entries  large 199,999       1 MiB
  mem-flat-print0 find T -type f -print0               same                 same                  1 MiB
  mem-flat-perm   find T -perm -u+x                    same                 same                  1 MiB
  mem-flat-exec   find T -type f -exec true {} +       same                 same                  2 MiB
  mem-chain-step  find T                               chain depth 1,000    chain depth 5,000     2 MiB
  mem-wide-entry  find T                               wide 10,000 files    wide 100,000 files    200 bytes an
                                                                                                  added entry

`large` keeps the default shape's proportions (directories, files and links as 50,000 : 930,000 : 20,000); its
largest directory holds a few dozen entries. `mem-wide-entry` grows by design: a directory's listing is held whole
while it is read, so its bound is per added entry.

The peak comes from /usr/bin/time, a small parent, so it is the program's own (a peak read by a parent survives
`exec`: a large parent would hide a small program's growth). GNU's time is read with `-f %M` (KiB), the BSD one
with `-l` (bytes); which one is probed, not assumed. The floor, `time true`'s peak, is printed and not gated.
Output: `TIME ...`, `FLOOR ...`, one `TREE` line per tree, one `MEM` line per run, one `ROW` line per row and tier
(`GREEN` or `RED` with the reasons), then `MEMORY-SUMMARY rows=N green=G red=R` and `MEMORY-TIME ...`, the seconds
spent building the trees, in the runs and removing the trees. Exit 0 when every row is green,
1 when any is red, 2 when the rows cannot run (no time program, no find, a tree that does not build).

--half halves every size (large 10,000 and 100,000 entries, chain 500 and 2,500 levels, wide 5,000 and 50,000
files) and keeps every bound; the per-entry figure still comes from the entries the two trees hold. macOS's job
passes it: there the chain of 5,000 levels takes over a minute to build and longer to remove. A `SIZES full` or
`SIZES half` line says which ran.

--rows NAME,... runs only the rows named (each still on both of its sizes). --scale N divides every size by N and counts each added entry N times in the per-entry figure (the self-test's
fakes, which report N times the growth; bounds unchanged). MEMORY_TIME names another program for /usr/bin/time (the
self-test's fake; never in a job).
"""
import argparse
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MKTREE = os.path.join(ROOT, 'tools', 'mktree')
TIME = os.environ.get('MEMORY_TIME', '/usr/bin/time')
SEED = '1'
RUN_TIMEOUT = 600

# The large tree's two sizes, in the default shape's proportions (50,000 : 930,000 : 20,000).
LARGE_SMALL = {'dirs': 1000, 'files': 18600, 'links': 400}
LARGE_LARGE = {'dirs': 10000, 'files': 186000, 'links': 4000}
CHAIN_SMALL = {'depth': 1000}
CHAIN_LARGE = {'depth': 5000}
WIDE_SMALL = {'files': 10000}
WIDE_LARGE = {'files': 100000}

# name, tree shape, small settings, large settings, arguments after the tree, records, bound kind, bound
ROWS = [
    ('mem-flat-walk', 'large', LARGE_SMALL, LARGE_LARGE, [], 'all', 'kib', 1024),
    ('mem-flat-print0', 'large', LARGE_SMALL, LARGE_LARGE, ['-type', 'f', '-print0'], 'files0', 'kib', 1024),
    ('mem-flat-perm', 'large', LARGE_SMALL, LARGE_LARGE, ['-perm', '-u+x'], 'uexec', 'kib', 1024),
    ('mem-flat-exec', 'large', LARGE_SMALL, LARGE_LARGE, ['-type', 'f', '-exec', 'true', '{}', '+'], 'none',
     'kib', 2048),
    ('mem-chain-step', 'chain', CHAIN_SMALL, CHAIN_LARGE, [], 'all', 'kib', 2048),
    ('mem-wide-entry', 'wide', WIDE_SMALL, WIDE_LARGE, [], 'all', 'per-entry', 200),
]


def scaled(settings, scale):
    return dict((k, max(1, v // scale)) for k, v in settings.items())


def sized(settings, half, scale):
    """A tree's settings as a run builds them: halved under --half, then divided by --scale."""
    return scaled(scaled(settings, 2) if half else settings, scale)


def probe_time():
    """'gnu' or 'bsd' by what the time program answers; None when neither works."""
    if not os.path.exists(TIME):
        return None
    try:
        v = subprocess.run([TIME, '--version'], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
        if b'GNU' in v.stdout:
            return 'gnu'
        b = subprocess.run([TIME, '-l', 'true'], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
        if b.returncode == 0 and b'maximum resident set size' in b.stderr:
            return 'bsd'
    except (OSError, subprocess.SubprocessError):
        return None
    return None


def parse_peak(kind, text):
    """The peak in KiB from what time wrote, or None."""
    if kind == 'gnu':
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        if lines and lines[-1].isdigit():
            return int(lines[-1])
        return None
    for ln in text.splitlines():
        if 'maximum resident set size' in ln:
            n = ln.split()[0]
            if n.isdigit():
                return (int(n) + 1023) // 1024
    return None


def measured(kind, cmd, sep):
    """One run through time: (status, records, stdout bytes, peak KiB or None, stderr head)."""
    fd, res = tempfile.mkstemp(prefix='memory-time-')
    os.close(fd)
    if kind == 'gnu':
        full = [TIME, '-f', '%M', '-o', res] + cmd
    else:
        full = [TIME, '-l', '-o', res] + cmd
    records = 0
    total = 0
    try:
        with tempfile.TemporaryFile() as err:
            p = subprocess.Popen(full, stdout=subprocess.PIPE, stderr=err)
            while True:
                b = p.stdout.read(1 << 16)
                if not b:
                    break
                total += len(b)
                if sep is not None:
                    records += b.count(sep)
            p.stdout.close()
            rc = p.wait(timeout=RUN_TIMEOUT)
            err.seek(0)
            head = err.read(300)
        with open(res, encoding='utf-8', errors='replace') as f:
            peak = parse_peak(kind, f.read())
    finally:
        os.unlink(res)
    return rc, records, total, peak, head


def build_tree(shape, settings, where):
    cmd = [sys.executable, '-I', MKTREE, shape, where, '--seed', SEED]
    for k in sorted(settings):
        cmd += ['--set', '%s=%d' % (k, settings[k])]
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=1800)
    out = p.stdout.decode('utf-8', 'replace').strip()
    if p.returncode != 0 or not out.startswith('TREE '):
        return None, out + p.stderr.decode('utf-8', 'replace')[-300:]
    entries = None
    for word in out.split():
        if word.startswith('entries='):
            entries = int(word[len('entries='):])
    return entries, out


def counts(top):
    """Regular files and entries with the owner's execute bit (each by its own record, links not followed),
    the top included; for the large tree only (at most 8 deep)."""
    files = uexec = 0
    st = os.lstat(top)
    uexec += bool(st.st_mode & stat.S_IXUSR)
    for d, dirs, names in os.walk(top):
        for n in dirs + names:
            st = os.lstat(os.path.join(d, n))
            files += stat.S_ISREG(st.st_mode)
            uexec += bool(st.st_mode & stat.S_IXUSR)
    return files, uexec


def remove_tree(where):
    if os.path.lexists(where):
        subprocess.run([sys.executable, '-I', MKTREE, '--remove', where], stdout=subprocess.DEVNULL, timeout=1800)


def run_rows(a):
    kind = probe_time()
    if kind is None:
        print('MEMORY REFUSED: no time program at %s that reports a peak' % TIME, flush=True)
        return 2
    tiers = [t for t in a.tiers.split(',') if t]
    finds = {}
    for t in tiers:
        f = os.path.abspath(os.path.join(a.bin_root, t, 'find'))
        if not os.access(f, os.X_OK):
            print('MEMORY REFUSED: no find at %s' % f, flush=True)
            return 2
        finds[t] = f
    print('TIME program=%s kind=%s' % (TIME, kind), flush=True)
    rc, _, _, floor, _ = measured(kind, ['true'], None)
    if rc != 0 or floor is None:
        print('MEMORY REFUSED: time true gave status %d peak %r' % (rc, floor), flush=True)
        return 2
    print('FLOOR time-true peak_kib=%d' % floor, flush=True)
    print('SIZES %s' % ('half' if a.half else 'full'), flush=True)
    work = a.work or tempfile.mkdtemp(prefix='prowl-memory-')
    os.makedirs(work, exist_ok=True)
    rows = ROWS
    if a.rows:
        want = a.rows.split(',')
        unknown = [r for r in want if r not in [x[0] for x in ROWS]]
        if unknown:
            print('MEMORY REFUSED: no row named %s' % ','.join(unknown), flush=True)
            return 2
        rows = [r for r in ROWS if r[0] in want]
    trees = {}
    made = []
    t0 = time.time()
    t_trees = t_runs = None
    try:
        for (_, shape, small, large, _, _, _, _) in rows:
            for size, settings in (('small', small), ('large', large)):
                key = (shape, size)
                if key in trees:
                    continue
                where = os.path.join(work, '%s-%s' % (shape, size))
                remove_tree(where)
                made.append(where)
                entries, line = build_tree(shape, sized(settings, a.half, a.scale), where)
                if entries is None:
                    print('MEMORY REFUSED: tree %s %s did not build: %s' % (shape, size, line), flush=True)
                    return 2
                files = uexec = None
                if shape == 'large':
                    files, uexec = counts(where)
                trees[key] = (where, entries, files, uexec)
                print('TREE %s size=%s %s' % (shape, size, line[len('TREE '):]), flush=True)
        t_trees = time.time()
        green = red = 0
        for t in tiers:
            for (name, shape, _, _, args, rec, bound_kind, bound) in rows:
                peaks = {}
                why = []
                for size in ('small', 'large'):
                    where, entries, files, uexec = trees[(shape, size)]
                    sep, want = b'\n', entries + 1
                    if rec == 'files0':
                        sep, want = b'\0', files
                    elif rec == 'uexec':
                        want = uexec
                    elif rec == 'none':
                        sep, want = None, 0
                    st, records, total, peak, head = measured(kind, [finds[t], where] + args, sep)
                    if rec == 'none':
                        records = total
                    peaks[size] = (peak, entries)
                    print('MEM row=%s tier=%s size=%s entries=%d status=%d records=%d want=%d peak_kib=%s '
                          'floor_kib=%d' % (name, t, size, entries, st, records, want,
                                            'none' if peak is None else peak, floor), flush=True)
                    if st != 0:
                        why.append('status-%s=%d (%s)' % (size, st, head.decode('utf-8', 'replace').strip()[:120]))
                    if records != want:
                        why.append('records-%s=%d/%d' % (size, records, want))
                    if peak is None:
                        why.append('no-peak-%s' % size)
                (ps, es), (pl, el) = peaks['small'], peaks['large']
                if ps is None or pl is None:
                    line = 'ROW %s tier=%s growth_kib=none' % (name, t)
                else:
                    growth = pl - ps
                    if bound_kind == 'kib':
                        line = 'ROW %s tier=%s growth_kib=%d bound_kib=%d' % (name, t, growth, bound)
                        if growth > bound:
                            why.append('growth')
                    else:
                        added = (el - es) * a.scale * (2 if a.half else 1)
                        per = growth * 1024.0 / added if added > 0 else float('inf')
                        line = ('ROW %s tier=%s growth_kib=%d added=%d bytes_per_entry=%.1f bound_bytes=%d'
                                % (name, t, growth, added, per, bound))
                        if per > bound:
                            why.append('growth')
                if why:
                    red += 1
                    print('%s RED %s' % (line, ' '.join(why)), flush=True)
                else:
                    green += 1
                    print('%s GREEN' % line, flush=True)
        t_runs = time.time()
        print('MEMORY-SUMMARY rows=%d green=%d red=%d' % (green + red, green, red), flush=True)
        return 1 if red else 0
    finally:
        if not a.keep:
            for where in made:
                remove_tree(where)
            if not a.work:
                shutil.rmtree(work, ignore_errors=True)
        t_end = time.time()
        if t_runs is not None:
            print('MEMORY-TIME trees_secs=%d runs_secs=%d removal_secs=%d' % (
                t_trees - t0, t_runs - t_trees, t_end - t_runs), flush=True)


# ---- self-test: fakes for time and find, rows that must pass and rows that must fail ----

FAKE_TIME = r'''
import os, subprocess, sys
kind = os.environ.get('FAKE_TIME_KIND', 'gnu')
args = sys.argv[1:]
if args == ['--version']:
    if kind == 'gnu':
        print('time (GNU Time) 1.9')
        sys.exit(0)
    sys.exit(1)
if kind == 'silent':
    sys.exit(1)
fmt = None
out = None
while args and args[0].startswith('-'):
    a = args.pop(0)
    if a == '-f':
        fmt = args.pop(0)
    elif a == '-o':
        out = args.pop(0)
    elif a == '-l':
        if kind != 'bsd':
            sys.exit(1)
rep = (out or '/dev/null') + '.peak'
env = dict(os.environ, FAKE_REPORT=rep)
if args == ['true']:
    rc = 0
    if out is None:
        sys.stderr.write('1310720  maximum resident set size\n')
else:
    rc = subprocess.call(args, env=env)
peak = 1280
if os.path.exists(rep):
    peak = int(open(rep).read())
    os.unlink(rep)
if out is not None:
    with open(out, 'w') as f:
        if kind == 'gnu':
            if rc != 0:
                f.write('Command exited with non-zero status %d\n' % rc)
            f.write('%d\n' % peak)
        elif kind == 'bsd':
            f.write('        0.00 real         0.00 user         0.00 sys\n')
            f.write('%20d  maximum resident set size\n' % (peak * 1024))
            f.write('                   0  page reclaims\n')
sys.exit(rc)
'''

FAKE_FIND = r'''
import os, stat, sys
top = sys.argv[1]
rest = sys.argv[2:]
per = int(os.environ.get('FAKE_PER_ENTRY', '0'))
scale = int(os.environ.get('FAKE_SCALE', '1'))
short = os.environ.get('FAKE_SHORT', '') == os.path.basename(top)
status = int(os.environ.get('FAKE_STATUS', '0'))
out = []
n = 0
def take(p, st):
    if rest == ['-type', 'f', '-print0']:
        if stat.S_ISREG(st.st_mode):
            out.append(p.encode() + b'\0')
    elif rest == ['-perm', '-u+x']:
        if st.st_mode & stat.S_IXUSR:
            out.append(p.encode() + b'\n')
    elif rest[:1] == ['-type']:
        pass
    else:
        out.append(p.encode() + b'\n')
take(top, os.lstat(top))
here = [top]
while here:
    d = here.pop()
    for e in sorted(os.listdir(d)):
        p = os.path.join(d, e)
        st = os.lstat(p)
        n += 1
        take(p, st)
        if stat.S_ISDIR(st.st_mode):
            here.append(p)
if short and out:
    out.pop()
sys.stdout.buffer.write(b''.join(out))
rep = os.environ.get('FAKE_REPORT')
if rep:
    with open(rep, 'w') as f:
        f.write('%d' % (2048 + per * n * scale // 1024))
sys.exit(status)
'''


def self_test():
    results = []

    def say(ok, what):
        results.append(ok)
        print('SELF-TEST %s %s' % ('PASS' if ok else 'FAIL', what), flush=True)

    # S1: parsing both formats
    say(parse_peak('gnu', 'Command exited with non-zero status 1\n6120\n') == 6120,
        'S1 GNU time: the last line is the peak in KiB, after a status line')
    say(parse_peak('bsd', '  0.00 real\n   1310720  maximum resident set size\n  234  page reclaims\n') == 1280,
        'S1 BSD time: the peak in bytes, read as KiB')
    say(parse_peak('gnu', '') is None and parse_peak('bsd', 'nothing\n') is None, 'S1 no peak written reads as none')
    # S2: the table is the contract's
    names = [r[0] for r in ROWS]
    say(names == ['mem-flat-walk', 'mem-flat-print0', 'mem-flat-perm', 'mem-flat-exec', 'mem-chain-step',
                  'mem-wide-entry'], 'S2 six rows, by name, in order')
    say(sum(LARGE_SMALL.values()) == 20000 and sum(LARGE_LARGE.values()) == 200000
        and CHAIN_SMALL == {'depth': 1000} and CHAIN_LARGE == {'depth': 5000}
        and WIDE_SMALL == {'files': 10000} and WIDE_LARGE == {'files': 100000},
        'S2 sizes: large 20,000 and 200,000 (with its top), chain 1,000 and 5,000, wide 10,000 and 100,000')
    say([(r[6], r[7]) for r in ROWS] == [('kib', 1024)] * 3 + [('kib', 2048), ('kib', 2048), ('per-entry', 200)],
        'S2 bounds: 1 MiB on three flat rows, 2 MiB on exec and chain, 200 bytes an added entry on wide')

    tmp = tempfile.mkdtemp(prefix='memory-self-test-')
    try:
        ft = os.path.join(tmp, 'time')
        with open(ft, 'w') as f:
            f.write('#!%s\n%s' % (sys.executable, FAKE_TIME))
        os.chmod(ft, 0o755)
        for t in ('native', 'release'):
            os.makedirs(os.path.join(tmp, 'bin', t))
            ff = os.path.join(tmp, 'bin', t, 'find')
            with open(ff, 'w') as f:
                f.write('#!%s\n%s' % (sys.executable, FAKE_FIND))
            os.chmod(ff, 0o755)

        def run(env, time=ft, extra=()):
            e = dict(os.environ, MEMORY_TIME=time, FAKE_SCALE='100')
            e.update(env)
            p = subprocess.run([sys.executable, '-I', os.path.abspath(__file__), '--bin-root',
                                os.path.join(tmp, 'bin'), '--scale', '100', '--work', os.path.join(tmp, 'work')]
                               + list(extra),
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=e, timeout=600)
            return p.returncode, p.stdout.decode('utf-8', 'replace')

        def rows(out, verdict):
            return sorted(set(ln.split()[1] for ln in out.splitlines()
                              if ln.startswith('ROW ') and (' %s' % verdict) in ln))

        def trees(out):
            got = {}
            for ln in out.splitlines():
                if ln.startswith('TREE '):
                    w = ln.split()
                    n = [x for x in w if x.startswith('entries=')]
                    got[(w[1], w[2])] = int(n[0][len('entries='):]) if n else None
            return got

        allrows = sorted(names)
        rc, out = run({'FAKE_PER_ENTRY': '0'})
        say(rc == 0 and rows(out, 'GREEN') == allrows and 'MEMORY-SUMMARY rows=12 green=12 red=0' in out,
            'S3 a walk that keeps nothing per entry: every row green on both tiers, exit 0')
        say('TIME program=%s kind=gnu' % ft in out and 'FLOOR time-true peak_kib=1280' in out
            and out.count('TREE ') == 6 and out.count('MEM row=') == 24,
            'S3 the time program, its floor, six trees and 24 runs are printed')
        say('MEMORY-TIME trees_secs=' in out and ' runs_secs=' in out and ' removal_secs=' in out,
            'S3 the seconds spent on the trees, the runs and the removal are printed')
        say('SIZES full' in out, 'S3 a run at full size says so: SIZES full')
        full = trees(out)
        rc, out = run({'FAKE_PER_ENTRY': '680'})
        say(rc == 1 and rows(out, 'RED') == allrows and 'MEMORY-SUMMARY rows=12 green=0 red=12' in out,
            'S4 680 bytes kept per entry (the walk at trunk): all six rows red by name, exit 1')
        rc, out = run({'FAKE_PER_ENTRY': '120'})
        say(rc == 1 and rows(out, 'GREEN') == ['mem-chain-step', 'mem-wide-entry']
            and rows(out, 'RED') == ['mem-flat-exec', 'mem-flat-perm', 'mem-flat-print0', 'mem-flat-walk'],
            'S5 120 bytes per entry: the wide and chain rows hold, the four flat rows are red')
        rc, out = run({'FAKE_PER_ENTRY': '300'})
        say(rc == 1 and 'mem-wide-entry' in rows(out, 'RED') and 'bytes_per_entry=300.' in out,
            'S5 300 bytes per entry: the wide row is red against 200')
        rc, out = run({'FAKE_PER_ENTRY': '680'}, extra=['--rows', 'mem-flat-walk,mem-chain-step'])
        say(rc == 1 and rows(out, 'RED') == ['mem-chain-step', 'mem-flat-walk'] and out.count('TREE ') == 4
            and 'mem-wide-entry' not in out, 'S5 --rows runs the rows named alone, on their trees alone')
        rc, out = run({}, extra=['--rows', 'mem-nothing'])
        say(rc == 2 and 'no row named mem-nothing' in out, 'S5 --rows refuses a row that does not exist')
        rc, out = run({'FAKE_STATUS': '1'})
        say(rc == 1 and rows(out, 'RED') == allrows and 'status-small=1' in out,
            'S6 a find that ends 1: every row red, the status named')
        rc, out = run({'FAKE_SHORT': 'large-large'})
        say(rc == 1 and rows(out, 'RED') == ['mem-flat-perm', 'mem-flat-print0', 'mem-flat-walk']
            and 'records-large=' in out,
            'S7 one record short on the large tree: the rows that print records are red, -exec is not')
        rc, out = run({'FAKE_TIME_KIND': 'bsd'})
        say(rc == 0 and 'kind=bsd' in out and 'MEMORY-SUMMARY rows=12 green=12 red=0' in out,
            'S8 the BSD time (peak in bytes) is probed and read')
        rc, out = run({'FAKE_TIME_KIND': 'silent'})
        say(rc == 2 and 'MEMORY REFUSED' in out and 'ROW ' not in out,
            'S9 a time program that reports no peak: refused, exit 2, no row')
        rc, out = run({}, time=os.path.join(tmp, 'no-such-time'))
        say(rc == 2 and 'MEMORY REFUSED' in out, 'S9 no time program: refused, exit 2')
        os.unlink(os.path.join(tmp, 'bin', 'release', 'find'))
        rc, out = run({})
        say(rc == 2 and 'no find at' in out, 'S9 a tier without find: refused, exit 2')
        say(not os.path.exists(os.path.join(tmp, 'work', 'large-large')), 'S10 the trees are removed after a run')
        os.symlink(os.path.join(tmp, 'bin', 'native', 'find'), os.path.join(tmp, 'bin', 'release', 'find'))
        rc, out = run({'FAKE_PER_ENTRY': '0'}, extra=['--half'])
        half = trees(out)
        say(rc == 0 and rows(out, 'GREEN') == allrows and 'MEMORY-SUMMARY rows=12 green=12 red=0' in out
            and 'SIZES half' in out,
            'S11 --half, a walk that keeps nothing per entry: every row green on both tiers, SIZES half, exit 0')
        say(len(full) == 6 and sorted(half) == sorted(full)
            and all(full[k] is not None and half[k] is not None and abs(2 * half[k] - full[k]) <= 2 for k in full),
            "S11 --half: each of the six trees holds half the entries of the full run's tree (within 1)")
        rc, out = run({'FAKE_PER_ENTRY': '300'}, extra=['--half'])
        say(rc == 1 and 'mem-wide-entry' in rows(out, 'RED') and 'bytes_per_entry=300.' in out,
            'S12 --half, 300 bytes per entry: the wide row red at 300, the figure from the entries the trees hold '
            '(a halving counted as a factor reads 150)')
        rc, out = run({'FAKE_PER_ENTRY': '680'}, extra=['--half'])
        say(rc == 1 and rows(out, 'GREEN') == ['mem-chain-step']
            and rows(out, 'RED') == sorted(set(allrows) - set(['mem-chain-step'])),
            'S12 --half, 680 bytes per entry: five rows red by name; the chain holds (2,000 added levels at 680 bytes '
            'is 1.3 MiB, inside its 2 MiB)')
        rc, out = run({'FAKE_PER_ENTRY': '1100'}, extra=['--half'])
        say(rc == 1 and rows(out, 'RED') == allrows and 'MEMORY-SUMMARY rows=12 green=0 red=12' in out,
            'S12 --half, 1,100 bytes per entry: all six rows red by name on both tiers')
        rc, out = run({'FAKE_PER_ENTRY': '120'}, extra=['--half'])
        say(rc == 1 and rows(out, 'GREEN') == ['mem-chain-step', 'mem-wide-entry']
            and rows(out, 'RED') == ['mem-flat-exec', 'mem-flat-perm', 'mem-flat-print0', 'mem-flat-walk'],
            'S12 --half, 120 bytes per entry: the four flat rows red, the wide and chain rows hold')
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    failed = results.count(False)
    print('SELF-TEST rows=%d failed=%d' % (len(results), failed), flush=True)
    return 1 if failed else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--bin-root', default=os.path.join(ROOT, 'target'))
    ap.add_argument('--tiers', default='native,release')
    ap.add_argument('--work')
    ap.add_argument('--keep', action='store_true')
    ap.add_argument('--scale', type=int, default=1)
    ap.add_argument('--half', action='store_true')
    ap.add_argument('--rows')
    ap.add_argument('--self-test', action='store_true')
    a = ap.parse_args()
    if a.self_test:
        return self_test()
    return run_rows(a)


if __name__ == '__main__':
    sys.exit(main())
