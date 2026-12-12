#!/usr/bin/env python3
"""Independent red controls for the ordered xargs transport. No GNU answers here."""
import argparse
import contextlib
import copy
import importlib.util
import io
import os
import pathlib
import re
import shutil
import signal
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('xargs_oracle', ROOT / 'tools/xargs-oracle.py')
x = importlib.util.module_from_spec(spec)
spec.loader.exec_module(x)


def outcome(argv=None, status=0, out=b'', err=b''):
    return {'status': status, 'stdout': out.hex(), 'stderr': err.hex(),
            'diagnostics': x.diagnostics(err), 'commands': argv or []}


def core():
    tests = []

    def wiring(workflow, checker, gate):
        for job in ('linux', 'macos'):
            block = re.search(r'^  ' + job + r':\n(.*?)(?=^  [a-z-]+:|\Z)', workflow, re.M | re.S)
            if not block or 'run: sh tools/check-xargs' not in block[1]:
                return False
        return ('--helper target/helpers/xprobe --bin-root target' in checker
                and 'leaf xargs-transport sh tools/check-xargs' in gate)

    def record_guard():
        old = os.environ.get('PROWL_IN_CONTAINER')
        os.environ['PROWL_IN_CONTAINER'] = '0'
        try:
            return refused(x.verify_oracle)
        finally:
            if old is None:
                os.environ.pop('PROWL_IN_CONTAINER', None)
            else:
                os.environ['PROWL_IN_CONTAINER'] = old

    def duplicate_json():
        at = ROOT / 'target/xargs/core'
        at.mkdir(parents=True, exist_ok=True)
        path = at / 'duplicate.jsonl'
        path.write_text('{"a": 1, "a": 2}\n')
        return refused(lambda: x.read_jsonl(path))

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
    row('xh-duplicate-json', duplicate_json)
    row('xh-record-guard', record_guard)
    row('xh-unknown-diagnostic', lambda: refused(lambda: x.diagnostics(b'xargs: undocumented surprise\n')))
    row('xh-nul-diagnostic', lambda: x.diagnostics(b'xargs: WARNING: a NUL character occurred\n')[0]['class'] == 'input')
    workflow = (ROOT / '.github/workflows/ci.yml').read_text()
    checker = (ROOT / 'tools/check-xargs').read_text()
    gate = (ROOT / 'tools/gate').read_text()
    row('xh-ci-wiring', lambda: wiring(workflow, checker, gate))
    row('xh-ci-wiring-red', lambda: not wiring(workflow.replace('run: sh tools/check-xargs', 'run: true', 1), checker, gate))
    row('xh-ci-tier-argument-red', lambda: not wiring(workflow, checker.replace('--bin-root target', ''), gate))
    row('xh-local-gate-red', lambda: not wiring(workflow, checker, gate.replace('leaf xargs-transport sh tools/check-xargs', '')))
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


def process_rows(helper, bin_root):
    failed = 0
    rows = 0

    def say(name, ok):
        nonlocal failed, rows
        rows += 1
        failed += not ok
        print(('PASS ' if ok else 'FAIL ') + name)

    evidence = ROOT / 'target/xargs'
    evidence.mkdir(parents=True, exist_ok=True)
    with contextlib.nullcontext(tempfile.mkdtemp(prefix='helper-', dir=evidence)) as tmp:
        work = pathlib.Path(tmp)
        calls = 0
        (work / 'home').mkdir()
        (work / 'tmp').mkdir()
        shutil.copyfile(helper, work / 'xprobe')
        (work / 'xprobe').chmod(0o755)

        def call(mode, extra=(), data=b''):
            nonlocal calls
            r = subprocess.run([b'./xprobe', mode] + list(extra), cwd=work, env=x.ENV.copy(),
                               input=data, capture_output=True, timeout=10)
            (work / ('direct-%d.stdout' % calls)).write_bytes(r.stdout)
            (work / ('direct-%d.stderr' % calls)).write_bytes(r.stderr)
            (work / ('direct-%d.status' % calls)).write_text(str(r.returncode) + '\n')
            calls += 1
            return r

        raw = [b'', bytes(range(1, 256)), b'a\nb', b"';$HOME", b'a', b'a']
        r = call(b'ok', raw)
        got = x.decode_commands((work / 'argv.bin').read_bytes())
        say('xh-helper-all-bytes', r.returncode == 0 and got == [[a.hex() for a in [b'./xprobe', b'ok'] + raw]])
        r = call(b'stdio')
        say('xh-helper-streams', r.returncode == 0 and r.stdout == b'helper-stdout\n' and r.stderr == b'helper-stderr\n')
        say('xh-helper-append', len(x.decode_commands((work / 'argv.bin').read_bytes())) == 2)
        r = call(b'stdin')
        say('xh-helper-eof', r.returncode == 0 and r.stdout == b'stdin=eof\n')
        say('xh-helper-nonempty-stdin', call(b'stdin', data=b'a').returncode == 122)
        say('xh-helper-exit-125', call(b'exit=125').returncode == 125)
        say('xh-helper-exit-255', call(b'exit=255').returncode == 255)
        say('xh-helper-self-signal', call(b'signal').returncode == -signal.SIGTERM)
        (work / 'argv.bin').write_bytes(b'malformed')
        say('xh-helper-bad-log', call(b'ok').returncode == 120 and (work / 'argv.bin').read_bytes() == b'malformed')

        # An independent fixture drives the entire replay path, not a fabricated GNU answer.
        case = {'name': 'xh-fixture', 'argv': ['stdio', 'a', ''], 'stdin': ''}
        expected = outcome([['7861726773', '737464696f', '61', '']],
                           out=b'helper-stdout\n', err=b'helper-stderr\n')
        table = [x.fixture_header([case]), {'name': case['name'], 'case_sha256': x.digest(case), 'result': expected}]
        with contextlib.redirect_stdout(io.StringIO()):
            bad = x.replay(table, [case], {'fixture': helper}, helper, work / 'replay', fixture=True)
        say('xh-replay-transport', not bad)
        changed = copy.deepcopy(table)
        changed[1]['result']['status'] = 7
        with contextlib.redirect_stdout(io.StringIO()):
            bad = x.replay(changed, [case], {'fixture': helper}, helper, work / 'red-replay', fixture=True)
        say('xh-replay-red-control', bad and (work / 'red-replay/fixture/xh-fixture/difference.json').is_file())
        if bin_root:
            # PR A explicitly checks today's scaffold through BOTH executable paths. This is not GNU parity.
            case = {'name': 'xh-scaffold', 'argv': [], 'stdin': ''}
            message = b'xargs: reading items from standard input is not implemented in this build yet\n'
            table = [x.fixture_header([case]), {'name': case['name'], 'case_sha256': x.digest(case),
                                               'result': outcome(status=1, err=message)}]
            binaries = {t: (bin_root / t / 'xargs').resolve() for t in ('native', 'release')}
            bad = x.replay(table, [case], binaries, helper, work / 'scaffold', fixture=True)
            say('xh-both-compiled-tiers', not bad)
            print('XARGS-ACTIVATION infrastructure-only GNU-behavior=not-run')
    print('XARGS-PROCESS rows=%d failed=%d' % (rows, failed))
    return bool(failed)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--helper', type=pathlib.Path)
    ap.add_argument('--bin-root', type=pathlib.Path)
    args = ap.parse_args()
    failed = core()
    if args.helper:
        failed |= process_rows(args.helper.resolve(), args.bin_root)
    elif args.bin_root:
        ap.error('--bin-root requires --helper')
    return int(failed)


if __name__ == '__main__':
    sys.exit(main())
