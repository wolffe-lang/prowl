#!/usr/bin/env python3
"""Active B-scope replay. Validate the entire immutable GNU table before selecting scope."""
import importlib.util
import json
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('x', ROOT / 'tools/xargs-oracle.py')
x = importlib.util.module_from_spec(spec)
spec.loader.exec_module(x)


def main():
    cases = x.read_jsonl(x.CASES)
    table = x.read_jsonl(ROOT / 'tests/xargs/gnu-record.jsonl')
    x.validate_table(table, cases)
    pending = {'x-line-posix2024', 'x-replace-twice'}
    assert {c['name'] for c in cases} >= pending
    evidence = ROOT / 'target/xargs'
    evidence.mkdir(parents=True, exist_ok=True)
    work = pathlib.Path(tempfile.mkdtemp(prefix='first-light-', dir=evidence))
    fails = rows = 0
    for tier in ('native', 'release'):
        binary = ROOT / 'target' / tier / 'xargs'
        x.require(binary.is_file(), 'missing ' + tier + ' binary')
        for case, entry in zip(cases, table[1:]):
            if case['name'] in pending:
                print('NOT-MEASURED ' + case['name'] + ' tier=' + tier + ' reason=later-option-stage')
                continue
            dest = work / tier / case['name']
            dest.mkdir(parents=True)
            got = x.run_case(binary, ROOT / 'target/helpers/xprobe', case, dest)
            fields = x.different(entry['result'], got)
            rows += 1
            fails += bool(fields)
            if fields:
                (dest / 'difference.json').write_text(json.dumps({'want': entry['result'], 'got': got}, indent=2) + '\n')
            print(('FAIL ' if fields else 'PASS ') + case['name'] + ' tier=' + tier + ' fields=' + (','.join(fields) or '-'))
    assert rows == 2384
    print('XARGS-FIRST-LIGHT rows=%d pending=4 failed=%d evidence=%s' % (rows, fails, work))
    return int(bool(fails))


if __name__ == '__main__':
    sys.exit(main())
