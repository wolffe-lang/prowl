#!/usr/bin/env python3
"""Independent red controls for the ordered xargs transport. No GNU answers here."""
import argparse
import copy
import importlib.util
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('xargs_oracle', ROOT / 'tools/xargs-oracle.py')
x = importlib.util.module_from_spec(spec)
spec.loader.exec_module(x)


def outcome(argv=None, status=0, out=b'', err=b''):
    return {'status': status, 'stdout': out.hex(), 'stderr': err.hex(),
            'diagnostics': x.diagnostics(err), 'commands': argv or []}


def core():
    tests = []

    def row(name, check):
        tests.append((name, check))

    def rejects(want, got, field):
        return field in x.different(want, got)

    def refused(call):
        try:
            call()
        except x.Refused:
            return True
        return False

    base = outcome([['2e2f7870726f6265', '6f6b', '61', '62']])
    row('xh-same', lambda: not x.different(base, copy.deepcopy(base)))
    row('xh-argv-order', lambda: rejects(base, outcome([base['commands'][0][:-2] + ['62', '61']]), 'commands'))
    row('xh-empty-position', lambda: rejects(outcome([['78', '', '61']]), outcome([['78', '61', '']]), 'commands'))
    row('xh-fixed-prefix', lambda: rejects(outcome([['78', '70', '61']]), outcome([['78', '61', '70']]), 'commands'))
    row('xh-drop-command', lambda: rejects(base, outcome(), 'commands'))
    row('xh-duplicate-command', lambda: rejects(base, outcome(base['commands'] * 2), 'commands'))
    row('xh-merge-batches', lambda: rejects(outcome([['78', '61'], ['78', '62']]), outcome([['78', '61', '62']]), 'commands'))
    row('xh-swap-commands', lambda: rejects(outcome([['78', '61'], ['78', '62']]), outcome([['78', '62'], ['78', '61']]), 'commands'))
    row('xh-lose-empty', lambda: rejects(outcome([['78', '']]), outcome([['78']]), 'commands'))
    row('xh-stdout-order', lambda: rejects(outcome(out=b'a\nb\n'), outcome(out=b'b\na\n'), 'stdout'))
    row('xh-stdout-multiplicity', lambda: rejects(outcome(out=b'a\na\n'), outcome(out=b'a\n'), 'stdout'))
    row('xh-stderr-bytes', lambda: rejects(outcome(err=b'xargs: unknown a\n'), outcome(err=b'xargs: unknown b\n'), 'stderr'))
    row('xh-diagnostic-operand', lambda: rejects(outcome(err=b'xargs: unknown a\n'), outcome(err=b'xargs: unknown b\n'), 'diagnostics'))
    row('xh-diagnostic-class', lambda: x.diagnostics(b'xargs: unmatched single quote\n')[0]['class'] == 'input')
    row('xh-status-127', lambda: rejects(outcome(status=123), outcome(status=127), 'status'))
    row('xh-signal-vs-exit', lambda: rejects(outcome(status=-15), outcome(status=125), 'status'))
    raw = [[b'./xprobe', b'', bytes(range(1, 256)), b'a\nb', b'a', b'a']]
    framed = x.encode_commands(raw)
    row('xh-framing-all-bytes', lambda: x.decode_commands(framed) == [[a.hex() for a in raw[0]]])
    row('xh-framing-two', lambda: len(x.decode_commands(framed + x.encode_commands([[b'x']], start=1))) == 2)
    row('xh-framing-truncated', lambda: refused(lambda: x.decode_commands(framed[:-1])))
    row('xh-framing-tail', lambda: refused(lambda: x.decode_commands(framed + b'x')))
    row('xh-framing-index', lambda: refused(lambda: x.decode_commands(x.encode_commands([[b'x']], start=1))))
    row('xh-framing-limit', lambda: refused(lambda: x.decode_commands(b'x' * (x.MAX_CAPTURE + 1))))
    cases = x.generated_cases()
    row('xh-generated-count', lambda: len(cases) == 1170)
    row('xh-generated-endpoints', lambda: cases[0]['name'] == 'xg-default-0000' and cases[-1]['name'] == 'xg-null-0584')
    row('xh-generated-input-order', lambda: cases[0]['stdin'] == '' and cases[1]['stdin'] == '61' and cases[584]['stdin'] == '000000')
    row('xh-generated-repeatable', lambda: x.digest(cases) == x.digest(x.generated_cases()))
    header = x.fixture_header([cases[0]])
    table = [header, {'name': cases[0]['name'], 'case_sha256': x.digest(cases[0]), 'result': base}]
    row('xh-table-valid', lambda: x.validate_table(table, [cases[0]], fixture=True) is None)
    changed = copy.deepcopy(table)
    changed[0]['helper_sha256'] = '0' * 64
    row('xh-stale-helper', lambda: refused(lambda: x.validate_table(changed, [cases[0]], fixture=True)))
    changed_case = copy.deepcopy(table)
    changed_case[1]['case_sha256'] = '0' * 64
    row('xh-stale-case', lambda: refused(lambda: x.validate_table(changed_case, [cases[0]], fixture=True)))
    row('xh-missing-row', lambda: refused(lambda: x.validate_table(table[:1], [cases[0]], fixture=True)))
    row('xh-zero-rows', lambda: refused(lambda: x.validate_table([x.fixture_header([])], [], fixture=True)))
    row('xh-duplicate-row', lambda: refused(lambda: x.validate_table(table + table[1:], [cases[0]], fixture=True)))
    row('xh-fixture-not-gnu', lambda: refused(lambda: x.validate_table(table, [cases[0]])))
    broken = copy.deepcopy(table)
    broken[1]['result']['stdout'] = 'not hex'
    row('xh-bad-result', lambda: refused(lambda: x.validate_table(broken, [cases[0]], fixture=True)))
    row('xh-memory-boundary', lambda: x.memory_ok(100, 100 + 2 * 1024 * 1024, 100, absolute=False))
    row('xh-memory-over', lambda: not x.memory_ok(100, 101 + 2 * 1024 * 1024, 100, absolute=False))
    row('xh-memory-absolute', lambda: not x.memory_ok(10 * 1024 * 1024, 10 * 1024 * 1024, 1))
    row('xh-cpu-boundary', lambda: x.cpu_ok(2.0, 1.0, 'release') and x.cpu_ok(3.0, 1.0, 'native'))
    row('xh-cpu-over', lambda: not x.cpu_ok(2.001, 1.0, 'release') and not x.cpu_ok(3.001, 1.0, 'native'))
    row('xh-cpu-scaling', lambda: x.scaling_ok(.1, .25) and not x.scaling_ok(.1, .251))
    row('xh-malformed-measurement', lambda: refused(lambda: x.cpu_ok(float('nan'), 1.0, 'release')))
    row('xh-diagnostic-order', lambda: rejects(outcome(err=b'xargs: unknown a\nxargs: unknown b\n'), outcome(err=b'xargs: unknown b\nxargs: unknown a\n'), 'diagnostics'))
    row('xh-child-stderr', lambda: x.diagnostics(b'helper-stderr\n')[0]['class'] == 'child')
    row('xh-invalid-class', lambda: refused(lambda: x.check_result(dict(base, diagnostics=[] if base['stderr'] else [{'class': 'bogus', 'bytes': ''}]))))
    failed = []
    for name, check in tests:
        try:
            ok = check()
        except Exception as e:
            ok = False
            print('%s exception=%s' % (name, e))
        print(('PASS ' if ok else 'FAIL ') + name)
        if not ok:
            failed.append(name)
    print('XARGS-CORE rows=%d failed=%d' % (len(tests), len(failed)))
    return len(failed) != 0


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--helper', type=pathlib.Path)
    ap.add_argument('--bin-root', type=pathlib.Path)
    args = ap.parse_args()
    failed = core()
    if args.helper:
        failed |= x.transport_tests(args.helper.resolve(), args.bin_root)
    elif args.bin_root:
        ap.error('--bin-root requires --helper')
    return int(failed)


if __name__ == '__main__':
    sys.exit(main())
