#!/usr/bin/env python3
"""tools/m1-cases' own rows. python3 only; reads the committed case files and generates into a scratch directory.

  MC1 each generated slice holds the contract's count: walk 96, glob 1,463, perm 192, expr 1,000, exec 60,
      pred 810, class 89 (3,710 in all)
  MC2 two generations give the same bytes, and the committed tests/cases/gen-*.jsonl are those bytes
      (`tools/m1-cases --check` exits 0, and 1 naming the slice when a committed file differs)
  MC3 every generated case loads as the harness loads a case, names a tree mktree can make, and no two case names
      (generated or by hand) differ only in letter case
  MC4 every expr case is a balanced expression of at most 3 levels over the slice's 10 atoms

Prints PASS or FAIL per row, then M1-CASES-ROWS rows=N failed=M; exit 1 when any row fails.
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
TOOL = ROOT / 'tools' / 'm1-cases'
CASES = ROOT / 'tests' / 'cases'
WANT = {'walk': 96, 'glob': 1463, 'perm': 192, 'expr': 1000, 'exec': 60, 'pred': 810, 'class': 89}
rows = fails = 0


def say(ok, what):
    global rows, fails
    rows += 1
    fails += not ok
    print('m1-cases-test: %s %s' % ('PASS' if ok else 'FAIL', what), flush=True)


def load(path):
    loader = importlib.machinery.SourceFileLoader(path.name.replace('-', '_'), str(path))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


def generate(out):
    r = subprocess.run([sys.executable, '-I', str(TOOL), '--out', str(out)], capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


def slices(directory):
    got = {}
    for name in WANT:
        p = pathlib.Path(directory) / ('gen-%s.jsonl' % name)
        got[name] = [json.loads(line) for line in p.read_text().splitlines() if line.strip()] if p.exists() else None
    return got


scratch = pathlib.Path(tempfile.mkdtemp(prefix='m1-cases-test-'))
try:
    rc1, out1 = generate(scratch / 'a')
    rc2, out2 = generate(scratch / 'b')
    got = slices(scratch / 'a') if rc1 == 0 else {k: None for k in WANT}
    counts = {k: (len(v) if v is not None else None) for k, v in got.items()}
    say(rc1 == 0 and counts == WANT, 'MC1 slice counts %s (want %s)%s' % (
        counts, WANT, '' if rc1 == 0 else ': ' + out1.strip()[-160:]))

    same = rc1 == 0 and rc2 == 0 and all(
        (scratch / 'a' / f).read_bytes() == (scratch / 'b' / f).read_bytes() for f in os.listdir(scratch / 'a'))
    committed = rc1 == 0 and all(
        (CASES / f).exists() and (CASES / f).read_bytes() == (scratch / 'a' / f).read_bytes()
        for f in os.listdir(scratch / 'a'))
    r = subprocess.run([sys.executable, '-I', str(TOOL), '--check'], capture_output=True, text=True)
    planted = scratch / 'planted'
    shutil.copytree(CASES, planted) if CASES.exists() else planted.mkdir()
    victim = planted / 'gen-glob.jsonl'
    if victim.exists():
        victim.write_text(victim.read_text().replace('"glob-0001"', '"glob-0001x"', 1))
    rp = subprocess.run([sys.executable, '-I', str(TOOL), '--check', '--cases', str(planted)],
                        capture_output=True, text=True)
    say(same and committed and r.returncode == 0 and rp.returncode == 1 and 'gen-glob.jsonl' in rp.stdout + rp.stderr,
        'MC2 two generations agree (%s), the committed files are them (%s), --check exits %d, and %d naming the '
        'changed slice' % (same, committed, r.returncode, rp.returncode))

    bad = []
    if rc1 == 0:
        oracle = load(ROOT / 'tools' / 'oracle.py')
        mk = oracle.MKTREE
        hand = scratch / 'all'
        hand.mkdir()
        for p in list(CASES.glob('*.jsonl')) if CASES.exists() else []:
            if not p.name.startswith('gen-'):
                shutil.copy(p, hand / p.name)
        for p in (scratch / 'a').glob('*.jsonl'):
            shutil.copy(p, hand / p.name)
        heard = io.StringIO()
        try:
            with contextlib.redirect_stdout(heard):
                every = oracle.load_cases(hand)
        except oracle.Refused as e:
            bad.append('load: %s' % e)
            every = []
        made = {}
        for c in every:
            t = c.get('tree') or {}
            if 'gen' in t:
                key = (t['gen'], t.get('seed', 1), tuple(t.get('set', [])))
                if key not in made:
                    try:
                        with contextlib.redirect_stdout(heard):
                            mk.spec(t['gen'], t.get('seed', 1), list(t.get('set', [])))
                        made[key] = True
                    except SystemExit:
                        made[key] = False
                if not made[key]:
                    bad.append('%s: mktree refuses %s' % (c['name'], key))
    say(rc1 == 0 and not bad, 'MC3 every case loads and names a tree mktree makes%s' % (
        ': ' + '; '.join(bad[:3]) if bad else ''))

    wrong = []
    if rc1 == 0 and got['expr']:
        gen = load(TOOL)
        atoms = [tuple(a) for a in gen.EXPR_ATOMS]
        for c in got['expr']:
            argv = c['argv'][1:]
            depth = level = 0
            i = 0
            while i < len(argv):
                w = argv[i]
                if w == '(':
                    level += 1
                    depth = max(depth, level)
                    i += 1
                elif w == ')':
                    level -= 1
                    if level < 0:
                        break
                    i += 1
                elif w in ('!', '-a', '-o', ','):
                    i += 1
                else:
                    hit = [a for a in atoms if tuple(argv[i:i + len(a)]) == a]
                    if not hit:
                        wrong.append('%s: %r is no atom' % (c['name'], w))
                        break
                    i += max(len(a) for a in hit)
            if level != 0 or depth > 3:
                wrong.append('%s: level %d, depth %d' % (c['name'], level, depth))
    say(rc1 == 0 and bool(got['expr']) and not wrong, 'MC4 every expr case is balanced, at most 3 deep, over the '
        '10 atoms%s' % (': ' + '; '.join(wrong[:3]) if wrong else ''))
finally:
    shutil.rmtree(scratch, ignore_errors=True)

print('M1-CASES-ROWS rows=%d failed=%d' % (rows, fails))
sys.exit(1 if fails else 0)
