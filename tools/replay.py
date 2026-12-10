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
same way. A case whose digest no longer matches its record is stale. A case is card-only when its record says so
or the head's class rules do (`tools/oracle.py`'s `classify`: a table recorded under older rules may call hosted what
the head knows to depend on the host). Card-only cases, cases this host does not run and cases with no record yet
are counted and printed by name and reason, never run; the card-only ones are also counted by reason. Exit 1 on any difference, stale
record or harness failure; 2 on a refusal.
"""
import argparse, fnmatch, importlib.util, json, os, pathlib, sys, tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location('prowl_oracle', ROOT / 'tools' / 'oracle.py')
oracle = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(oracle)


def load_table(path):
    """-> (head, {name: row}), or (None, {}) when there is no table."""
    path = pathlib.Path(path)
    if not path.is_file():
        return None, {}
    lines = [json.loads(x) for x in path.read_text().splitlines() if x.strip()]
    if not lines or lines[0].get('record') != 1:
        oracle.refuse('%s does not start with a record head' % path)
    return lines[0], {x['name']: x for x in lines[1:]}


def same(want, got, merged):
    """Whether two outcomes in the table's form agree as a replay compares them: the status, each stream's records
    and, for a merged case, the merged run's status."""
    if want['status'] != got['status'] or want['stdout']['records_sha256'] != got['stdout']['records_sha256']:
        return False
    if want['stderr']['records_sha256'] != got['stderr']['records_sha256']:
        return False
    if merged and (want.get('merged') or {}).get('status') != (got.get('merged') or {}).get('status'):
        return False
    return True


def why_not(want, got):
    """The first part that differs, for the report."""
    if want['status'] != got['status']:
        return 'status %s, GNU %s' % (got['status'], want['status'])
    if want['stdout']['records_sha256'] != got['stdout']['records_sha256']:
        return 'stdout: %d records, GNU %d' % (got['stdout']['records'], want['stdout']['records'])
    if want['stderr']['records_sha256'] != got['stderr']['records_sha256']:
        return 'stderr: %r, GNU %r' % ((got['stderr'].get('text') or '')[:160], (want['stderr'].get('text') or '')[:160])
    return 'merged status %s, GNU %s' % ((got.get('merged') or {}).get('status'), (want.get('merged') or {}).get('status'))


def run_prowl(case, binary, scratch):
    """-> (outcome, harness failure or None): prowl on a fresh tree, the tree read before and after."""
    home = scratch / 'home'
    home.mkdir(parents=True)
    work = scratch / 'tree'
    work.mkdir(parents=True)
    oracle.make_tree(work, case.get('tree'))
    before = oracle.read_tree(work)
    outcome = oracle.run_one(binary, case['prog'], case, work, home)
    if case.get('merged'):
        outcome.append(oracle.run_one(binary, case['prog'], case, work, home, merged=True))
    if oracle.read_tree(work) != before:
        return outcome, 'prowl changed the tree'
    return outcome, None


KINDS = ('agree', 'in-order', 'reviewed', 'blocked', 'differ', 'stale', 'harness', 'card-only', 'not-this-host',
         'unrecorded', 'no-table')


def replay(cases, head, table, bin_dir, host, reviews, blocked, scratch_root):
    """-> counts; prints one line per case that is not a plain agreement. `head` is None when there is no table."""
    counts = dict.fromkeys(KINDS, 0)
    counts['reasons'] = {}
    if head is None:
        counts['no-table'] = len(cases)
        print('replay: no table: %d case(s) not replayed' % len(cases), flush=True)
        return counts
    for case in cases:
        name = case['name']
        row = table.get(name)
        if row is None:
            counts['unrecorded'] += 1
            print('UNRECORDED %s (no record yet: the next run of the oracle image records it)' % name, flush=True)
            continue
        if row.get('case_sha256') != oracle.case_sha(case):
            counts['stale'] += 1
            print('STALE %s (the case moved since its record: record it again)' % name, flush=True)
            continue
        # the head's rules as well as the record's: a table recorded under older rules may call hosted what the
        # head knows to depend on the host
        rule, rule_why, rule_macos = oracle.classify(case)
        if row.get('replay') != 'hosted' or rule != 'hosted':
            why = row.get('why') if row.get('replay') != 'hosted' else rule_why
            counts['card-only'] += 1
            counts['reasons'][why] = counts['reasons'].get(why, 0) + 1
            print('CARD-ONLY %s (%s)' % (name, why), flush=True)
            continue
        if host == 'macos' and not (row.get('macos') and rule_macos):
            counts['not-this-host'] += 1
            print('NOT-THIS-HOST %s (GNU\'s Linux result is not the bar on macOS)' % name, flush=True)
            continue
        if not row.get('gnu'):
            counts['harness'] += 1
            print('HARNESS %s (the record holds no outcome: %s)' % (name, row.get('harness')), flush=True)
            continue
        scratch = scratch_root / name
        try:
            outcome, broken = run_prowl(case, (bin_dir / case['prog']).resolve(), scratch)
        finally:
            oracle.MKTREE.remove(scratch)
        if broken:
            counts['harness'] += 1
            print('HARNESS %s (%s)' % (name, broken), flush=True)
            continue
        merged = bool(case.get('merged'))
        got = oracle.gnu_entry(outcome, merged)
        want = row['gnu']
        if same(want, got, merged):
            counts['agree'] += 1
            if want['stdout']['sha256'] == got['stdout']['sha256'] and want['stderr']['sha256'] == got['stderr']['sha256']:
                counts['in-order'] += 1
            continue
        entry = reviews.get(name) or blocked.get(name)
        kind = 'reviewed' if name in reviews else 'blocked'
        if entry and entry.get('case_sha256') == row['case_sha256'] and entry.get('prowl') \
                and same(oracle.gnu_entry(entry['prowl'], merged), got, merged):
            counts[kind] += 1
            continue
        counts['differ'] += 1
        print('DIFFER %s (%s)' % (name, why_not(want, got)), flush=True)
    return counts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--bin', default='target/native')
    ap.add_argument('--table', default=str(ROOT / 'tests' / 'gnu-record.jsonl'))
    ap.add_argument('--only')
    a = ap.parse_args()
    host = 'linux' if sys.platform.startswith('linux') else 'macos'
    try:
        cases = oracle.load_cases(ROOT / 'tests' / 'cases')
        cases = [c for c in cases if not a.only or fnmatch.fnmatchcase(c['name'], a.only)]
        selected, skipped = oracle.runnable(cases, host, {'PROWL_TMPFS': 'replay'})
        head, table = load_table(a.table)
        if head is not None:
            print('replay: %s, recorded %s at %s in %s (find %s, %s)' % (
                a.table, head.get('recorded'), head.get('prowl', '')[:12], head.get('image'),
                head.get('find_sha256', '')[:12], head.get('libc')), flush=True)
        reviews = json.loads((ROOT / 'tests' / 'divergences.json').read_text())
        blocked = json.loads((ROOT / 'tests' / 'upstream-blocked.json').read_text())
        scratch = pathlib.Path(tempfile.mkdtemp(prefix='replay-'))
        try:
            counts = replay(selected, head, table, ROOT / a.bin, host, reviews, blocked, scratch)
        finally:
            oracle.MKTREE.remove(scratch)
    except oracle.Refused as e:
        print('replay: REFUSED: %s' % e, flush=True)
        return 2
    for why, n in sorted(counts['reasons'].items()):
        print('CARD-ONLY-REASON %d %s' % (n, why), flush=True)
    print('REPLAY host=%s cases=%d %s' % (host, len(selected), ' '.join('%s=%d' % (k, counts[k]) for k in KINDS)),
          flush=True)
    return 1 if counts['differ'] or counts['stale'] or counts['harness'] else 0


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
        # a table recorded under older rules: the batch case's row says hosted; the head's rules make it card-only
        batch = dict(case, name='exec-batch', argv=['t', '-exec', 'echo', '{}', '+'])
        old_table = tmp / 'old-table.jsonl'
        (tmp / 'rec-old').mkdir()
        oracle.oracle([batch], {'find': progs['plain']}, bins['plain'], tmp / 'rec-old', {}, {}, 'SELF',
                      record=old_table)
        lines = [json.loads(x) for x in old_table.read_text().splitlines()]
        for x in lines[1:]:
            x.update(replay='hosted', why='', macos=True)
        old_table.write_text(''.join(json.dumps(x, sort_keys=True) + '\n' for x in lines))
        c8, b8 = run([batch], 'rev', tab=old_table)
        say(b8 is None and c8.get('card-only') == 1 and c8.get('agree') == 0 and c8.get('differ') == 0,
            'RP8 a case the head\'s rules make card-only is card-only, though the table says hosted (%s)'
            % ((b8 or c8),))
        both = tmp / 'both-table.jsonl'
        (tmp / 'rec-both').mkdir()
        oracle.oracle([owners, batch], {'find': progs['plain']}, bins['plain'], tmp / 'rec-both', {}, {}, 'SELF',
                      record=both)
        c9, b9 = run([owners, batch], 'plain', tab=both)
        reasons = c9.get('reasons') or {}
        say(b9 is None and c9.get('card-only') == 2 and len(reasons) == 2 and sorted(reasons.values()) == [1, 1]
            and any('account' in k for k in reasons) and any('batch' in k for k in reasons),
            'RP9 card-only cases are counted by reason (%s)' % ((b9 or reasons),))
    finally:
        oracle.MKTREE.remove(tmp)
    print('REPLAY-SELF-TEST rows=%d failed=%d' % (rows, fails))
    return 1 if fails else 0


if __name__ == '__main__':
    if sys.argv[1:] == ['--self-test']:
        sys.exit(self_test())
    sys.exit(main())
