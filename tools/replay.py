#!/usr/bin/env python3
"""GNU's recorded results, replayed: prowl's find and xargs against the table a run of the oracle image wrote
(`tools/oracle.py --record`), with no GNU program and no image on this host.

    tools/replay [--bin target/native] [--table tests/gnu-record.jsonl] [--only GLOB]
    tools/replay --self-test

The table (`tests/gnu-record.jsonl`) holds a first line naming what made it (the image, the pinned programs'
digests, the C library, the commit and the time), then per case: its digest, its class (`hosted`, or `card-only`
with the reason: a result that depends on the host the image ran on), whether the result is also macOS's bar, and
GNU's outcome: the status, and each stream's exact digest beside the digest of its records (lines, or names ended
by NUL), sorted. Directory order belongs to each file system, and this host's are not the image's, so a hosted
case agrees when the status, the stdout records and the stderr records agree (and, for a merged case, the merged
run's status); the exact digests only count how many also agree in order, never gate. A case published in
`tests/divergences.json` or `tests/upstream-blocked.json` agrees when prowl's outcome is its entry's, compared the
same way. A case whose digest no longer matches its record is stale. Card-only cases, cases this host does not run
and cases with no record yet are counted and printed by name and reason, never run. Exit 1 on any difference, stale
record or harness failure; 2 on a refusal.
"""
import argparse, fnmatch, importlib.util, json, os, pathlib, sys, tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location('prowl_oracle', ROOT / 'tools' / 'oracle.py')
oracle = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(oracle)


def load_table(path):
    """-> (head, {name: row}), or (None, {}) when there is no table."""
    raise NotImplementedError('replay: load_table')


def replay(cases, head, table, bin_dir, host, reviews, blocked, scratch_root):
    """-> counts; prints one line per case that is not a plain agreement. `head` is None when there is no table."""
    raise NotImplementedError('replay: replay')


def main():
    raise NotImplementedError('replay: main')


def self_test():
    rows = fails = 0

    def say(ok, what):
        nonlocal rows, fails
        rows += 1
        fails += not ok
        print('replay-self-test: %s %s' % ('PASS' if ok else 'FAIL', what), flush=True)

    tmp = pathlib.Path(tempfile.mkdtemp(prefix='replay-self-test-'))
    try:
        progs = {}
        for mode in ('plain', 'odd'):
            p = tmp / ('stand-in-' + mode)
            p.write_text(oracle.STAND_IN % mode)
            p.chmod(0o755)
            progs[mode] = p
        bins = {}
        for mode, p in progs.items():
            d = tmp / ('bin-' + mode)
            d.mkdir()
            (d / 'find').symlink_to(p)
            bins[mode] = d
        # a stand-in that prints the same records in the reverse order
        rev = tmp / 'bin-rev'
        rev.mkdir()
        (rev / 'find').write_text('#!/bin/sh\n"%s" "$@" > "$HOME/rev.$$"; s=$?; tail -r "$HOME/rev.$$" 2>/dev/null '
                                  '|| tac "$HOME/rev.$$"; rm -f "$HOME/rev.$$"; exit $s\n' % progs['plain'])
        (rev / 'find').chmod(0o755)
        case = {'name': 'walk-basic', 'prog': 'find', 'argv': ['t'], 'tree': {'gen': 'basic', 'seed': 7, 'at': 't'}}
        owners = {'name': 'user-x', 'prog': 'find', 'argv': ['t', '-user', 'root'], 'tree': case['tree']}
        table = tmp / 'table.jsonl'
        (tmp / 'rec-out').mkdir()
        oracle.oracle([case, owners], {'find': progs['plain']}, bins['plain'], tmp / 'rec-out', {}, {}, 'SELF',
                      record=table)

        def run(cases, binname, tab=table):
            try:
                head, rows_ = load_table(tab)
                counts = replay(cases, head, rows_, bins.get(binname, rev),
                                'macos' if sys.platform == 'darwin' else 'linux', {}, {}, tmp / ('scratch-' + binname))
                return counts, None
            except Exception as e:
                return {}, '%s: %s' % (type(e).__name__, e)

        c1, b1 = run([case], 'plain')
        say(b1 is None and c1.get('agree') == 1 and c1.get('in-order') == 1,
            'RP1 a recorded case replays and agrees, in order too (%s)' % ((b1 or c1),))
        c2, b2 = run([case], 'odd')
        say(b2 is None and c2.get('differ') == 1 and c2.get('agree') == 0,
            'RP2 another status is a difference (%s)' % ((b2 or c2),))
        c3, b3 = run([dict(case, argv=['t', '-print'])], 'plain')
        say(b3 is None and c3.get('stale') == 1 and c3.get('agree') == 0,
            'RP3 a case moved since its record is stale (%s)' % ((b3 or c3),))
        c4, b4 = run([owners], 'plain')
        say(b4 is None and c4.get('card-only') == 1 and c4.get('agree') == 0,
            'RP4 a card-only case is counted with its reason and not run (%s)' % ((b4 or c4),))
        c5, b5 = run([case], 'rev')
        say(b5 is None and c5.get('agree') == 1 and c5.get('in-order') == 0,
            'RP5 the same records in another order agree, and are counted out of order (%s)' % ((b5 or c5),))
        c6, b6 = run([case], 'plain', tab=tmp / 'none.jsonl')
        say(b6 is None and c6.get('no-table') == 1 and c6.get('agree') == 0,
            'RP6 with no table nothing is replayed, and the count says so (%s)' % ((b6 or c6),))
        c7, b7 = run([dict(case, name='walk-new')], 'plain')
        say(b7 is None and c7.get('unrecorded') == 1,
            'RP7 a case with no record yet is counted by name, not run (%s)' % ((b7 or c7),))
    finally:
        oracle.MKTREE.remove(tmp)
    print('REPLAY-SELF-TEST rows=%d failed=%d' % (rows, fails))
    return 1 if fails else 0


if __name__ == '__main__':
    if sys.argv[1:] == ['--self-test']:
        sys.exit(self_test())
    sys.exit(main())
