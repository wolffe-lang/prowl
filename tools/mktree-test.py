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
}

a = mk.digest(mk.spec('breadth', 7, SMALL['breadth']))
b = mk.digest(mk.spec('breadth', 7, SMALL['breadth']))
c = mk.digest(mk.spec('breadth', 8, SMALL['breadth']))
say(a == b and a != c, 'MK1 one seed gives one spec; another seed another (%s %s)' % (a[:12], c[:12]))

committed = json.load(open(os.path.join(ROOT, 'tests', 'mktree.json')))
for tree, sets in SMALL.items():
    key = ' '.join([tree, 'seed=7'] + sets)
    entries = mk.spec(tree, 7, sets)
    got = mk.digest(entries)
    say(committed.get(key) == got, 'MK2 %s: %d entries, digest %s, committed %s' % (
        key, len(entries), got[:12], (committed.get(key) or 'none')[:12]))

scratch = tempfile.mkdtemp(prefix='mktree-test-')
try:
    for tree in ('basic', 'breadth', 'chain'):
        entries = mk.spec(tree, 7, SMALL[tree])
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
