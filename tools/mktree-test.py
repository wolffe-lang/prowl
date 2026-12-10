#!/usr/bin/env python3
"""tools/mktree's own rows. python3 only; builds under a scratch directory and removes it.

  MK1 a spec is the same twice from one seed, and another seed gives another breadth tree
  MK2 every tree's digest equals the one committed in tests/mktree.json (the same on every host)
  MK3 basic, breadth and chain build, and the tree on disk holds every entry of the spec as made
  MK4 a chain deeper than PATH_MAX builds and checks (one descent per level)
  MK5 two names in one directory that differ only in letter case are refused, unless allowed
  MK6 a DIR that exists, an unknown tree and an unknown setting are refused (exit 2)
  MK7 --remove takes away a tree deeper than PATH_MAX and Python's recursion limit
  MK8 every tree at its default size, at seeds 1 and 7, names no path twice (the wide tree's million files
      included): the spec is made in memory, nothing is built
  MK9 odd-names holds every name of one and two symbols over `a b . * ? [ ] ! ^ - \\` but `.` and `..`, each a
      file at the top, and builds with exactly those names on disk
  MK10 modes holds 56 files of seeded modes (setuid and setgid among them, never sticky) and 8 empty directories
      of fixed modes (sticky among them), and each built entry's mode on disk is its spec's
  MK11 every link a tree holds has mode 0777 on disk, on every host (macOS gives a link the umask's mode unless
      told otherwise; Linux's are always 0777), so a test of a link's own mode answers the same on both
  MK12 class-names holds every byte 0x01-0x7f but `.` and `/` as a one-byte file name: the lowercase letters under
      l/, the capitals under u/ (macOS folds case), the other 73 under o/; it builds with exactly those names on
      disk

Prints PASS or FAIL per row, then MKTREE-ROWS rows=N failed=M; exit 1 when any row fails.
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOL = os.path.join(ROOT, 'tools', 'mktree')
loader = importlib.machinery.SourceFileLoader('mktree', TOOL)
mk = importlib.util.module_from_spec(importlib.util.spec_from_loader('mktree', loader))
loader.exec_module(mk)
rows = fails = 0


def say(ok, what):
    global rows, fails
    rows += 1
    fails += not ok
    print('mktree-test: %s %s' % ('PASS' if ok else 'FAIL', what), flush=True)


def run(*args):
    r = subprocess.run([sys.executable, '-I', TOOL] + list(args), capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


SMALL = {
    'basic': [],
    'breadth': ['dirs=5', 'files=20'],
    'chain': [],
    'large': ['dirs=200', 'files=3000', 'links=60'],
    'wide': ['files=500'],
    'odd-names': [],
    'modes': [],
    'class-names': [],
}


def spec_or_refusal(tree, seed, sets):
    heard = io.StringIO()
    try:
        with contextlib.redirect_stdout(heard):
            return mk.spec(tree, seed, sets), ''
    except SystemExit:
        return None, heard.getvalue().strip().replace('mktree: REFUSED: ', '')


a = mk.digest(mk.spec('breadth', 7, SMALL['breadth']))
b = mk.digest(mk.spec('breadth', 7, SMALL['breadth']))
c = mk.digest(mk.spec('breadth', 8, SMALL['breadth']))
say(a == b and a != c, 'MK1 one seed gives one spec; another seed another (%s %s)' % (a[:12], c[:12]))

committed = json.load(open(os.path.join(ROOT, 'tests', 'mktree.json')))
for tree, sets in SMALL.items():
    key = ' '.join([tree, 'seed=7'] + sets)
    entries, why = spec_or_refusal(tree, 7, sets)
    got = mk.digest(entries) if entries is not None else 'refused: ' + why
    say(committed.get(key) == got, 'MK2 %s: %d entries, digest %s, committed %s' % (
        key, len(entries or []), got[:40], (committed.get(key) or 'none')[:12]))

scratch = tempfile.mkdtemp(prefix='mktree-test-')
try:
    for tree in ('basic', 'breadth', 'chain', 'odd-names', 'modes'):
        entries, why = spec_or_refusal(tree, 7, SMALL[tree])
        if entries is None:
            say(False, 'MK3 %s: no spec (%s)' % (tree, why))
            continue
        where = os.path.join(scratch, tree)
        rc, out = run(tree, where, '--seed', '7', *sum((['--set', s] for s in SMALL[tree]), []))
        bad = mk.check(where, entries) if rc == 0 else ['did not build: ' + out.strip()]
        count = sum(len(d) + len(f) for _, d, f in os.walk(where))
        say(rc == 0 and not bad and count == len(entries) and out.strip().endswith(mk.digest(entries)),
            'MK3 %s builds as its spec says (%d entries on disk, %d in the spec)%s' % (
                tree, count, len(entries), '' if not bad else ': ' + '; '.join(bad[:3])))
    deep = os.path.join(scratch, 'deep')
    rc, out = run('chain', deep, '--set', 'depth=2100')
    entries = mk.spec('chain', 1, ['depth=2100'])
    bad = mk.check(deep, entries) if rc == 0 else ['did not build: ' + out.strip()]
    say(rc == 0 and not bad and len(entries[-1][1]) > 4096, 'MK4 a chain 2,100 deep (a %d-byte path) builds and checks'
        % len(entries[-1][1]))
    rc, out = run('--remove', deep)
    say(rc == 0 and not os.path.lexists(deep), 'MK7 --remove takes the 2,100-deep chain away (exit %d)' % rc)

    # MK9
    symbols = ['a', 'b', '.', '*', '?', '[', ']', '!', '^', '-', '\\']
    want = sorted(set(symbols + [x + y for x in symbols for y in symbols]) - {'.', '..'})
    entries, why = spec_or_refusal('odd-names', 7, [])
    where = os.path.join(scratch, 'odd')
    got = []
    if entries is not None:
        rc, out = run('odd-names', where, '--seed', '7')
        got = sorted(os.listdir(where)) if rc == 0 else []
    say(entries is not None and sorted(p for k, p, _ in entries if k == 'f') == want
        and all(k == 'f' for k, _, _ in entries) and got == want,
        'MK9 odd-names: %d names wanted, %s in the spec, %d on disk%s' % (
            len(want), len(entries) if entries is not None else 'none', len(got), '' if entries is not None else ' (' + why + ')'))

    # MK10
    entries, why = spec_or_refusal('modes', 7, [])
    where = os.path.join(scratch, 'modes')
    wrong = []
    shape = False
    if entries is not None:
        files = [(p, x[0]) for k, p, x in entries if k == 'f']
        dirs = [(p, x) for k, p, x in entries if k == 'd']
        shape = (len(files) == 56 and len(dirs) == 8 and not any(m & 0o1000 for _, m in files)
                 and any(m & 0o4000 for _, m in files) and any(m & 0o2000 for _, m in files)
                 and any(m & 0o1000 for _, m in dirs))
        rc, out = run('modes', where, '--seed', '7')
        for path, mode in files + dirs:
            try:
                on_disk = os.lstat(os.path.join(where, path)).st_mode & 0o7777
            except OSError as e:
                wrong.append('%s: %s' % (path, e.strerror))
                continue
            if on_disk != mode:
                wrong.append('%s: %o, not %o' % (path, on_disk, mode))
    say(entries is not None and shape and not wrong,
        'MK10 modes: 56 files and 8 directories as their spec says%s' % (
            ' (' + why + ')' if entries is None else ('' if shape else ' (not that shape)')
            + (': ' + '; '.join(wrong[:3]) if wrong else '')))

    # MK12
    lower = [chr(b) for b in range(0x61, 0x7b)]
    upper = [chr(b) for b in range(0x41, 0x5b)]
    other = [chr(b) for b in range(1, 0x80) if chr(b) not in lower + upper + ['.', '/']]
    want = sorted(['l', 'u', 'o'] + ['l/' + c for c in lower] + ['u/' + c for c in upper] + ['o/' + c for c in other])
    entries, why = spec_or_refusal('class-names', 7, [])
    where = os.path.join(scratch, 'classes')
    on_disk = []
    if entries is not None:
        rc, out = run('class-names', where, '--seed', '7')
        if rc == 0:
            for d in ('l', 'u', 'o'):
                on_disk += [d] + [d + '/' + n for n in os.listdir(os.path.join(where, d))]
            on_disk.sort()
    say(entries is not None and sorted(p for _, p, _ in entries) == want and len(other) == 73
        and all(k == 'f' for k, p, _ in entries if '/' in p) and on_disk == want,
        'MK12 class-names: %d names wanted, %s in the spec, %d on disk%s' % (
            len(want), len(entries) if entries is not None else 'none', len(on_disk),
            '' if entries is not None else ' (' + why + ')'))

    # MK11
    where = os.path.join(scratch, 'linked')
    rc, out = run('basic', where, '--seed', '7')
    modes = {}
    if rc == 0:
        for d, dirs, files in os.walk(where):
            for n in dirs + files:
                full = os.path.join(d, n)
                if os.path.islink(full):
                    modes[os.path.relpath(full, where)] = os.lstat(full).st_mode & 0o7777
    say(rc == 0 and modes and all(m == 0o777 for m in modes.values()),
        'MK11 every link in basic has mode 0777 on disk (%s)' % (
            ', '.join('%s %o' % kv for kv in sorted(modes.items())) if rc == 0 else out.strip()))
finally:
    mk.remove(scratch)

saved = mk.BUILDERS['basic']
mk.BUILDERS['basic'] = lambda s, o: [('f', 'Readme', (0o644, 0)), ('f', 'README', (0o644, 0))]
try:
    rc = 0
    try:
        mk.spec('basic', 1, [])
    except SystemExit as e:
        rc = e.code
    ok_refused = rc == 2
    allowed = len(mk.spec('basic', 1, ['fold=allow'])) == 2
finally:
    mk.BUILDERS['basic'] = saved
say(ok_refused and allowed, 'MK5 names that fold together are refused, and allowed with fold=allow')

scratch = tempfile.mkdtemp(prefix='mktree-test-')
try:
    rc1, out1 = run('basic', scratch)
    rc2, out2 = run('meadow', os.path.join(scratch, 'x'))
    rc3, out3 = run('chain', os.path.join(scratch, 'y'), '--set', 'width=3')
finally:
    mk.remove(scratch)
say(rc1 == 2 and 'exists' in out1 and rc2 == 2 and 'no tree named' in out2 and rc3 == 2 and 'no setting' in out3,
    'MK6 an existing DIR, an unknown tree and an unknown setting are refused (exit %d %d %d)' % (rc1, rc2, rc3))

# MK8
twice = []
for tree in sorted(mk.BUILDERS):
    for seed in (1, 7):
        heard = io.StringIO()
        try:
            with contextlib.redirect_stdout(heard):
                n = len(mk.spec(tree, seed, []))
        except SystemExit:
            twice.append('%s seed %d: %s' % (tree, seed, heard.getvalue().strip().replace('mktree: REFUSED: ', '')))
say(not twice, 'MK8 every default tree at seeds 1 and 7 names no path twice%s' % (': ' + '; '.join(twice) if twice else ''))

print('MKTREE-ROWS rows=%d failed=%d' % (rows, fails))
sys.exit(1 if fails else 0)
