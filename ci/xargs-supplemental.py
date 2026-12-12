#!/usr/bin/env python3
"""Supplemental GNU replay, with two explicit first-light dependency witnesses."""
import importlib.util
import json
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('x', ROOT / 'tools/xargs-oracle.py')
x = importlib.util.module_from_spec(spec)
spec.loader.exec_module(x)
spec = importlib.util.spec_from_file_location('g', ROOT / 'ci/xargs-supplemental-cases.py')
g = importlib.util.module_from_spec(spec)
spec.loader.exec_module(g)


def refusal(message, commands=()):
    err = (message + '\n').encode()
    return {'status': 1, 'stdout': '', 'stderr': err.hex(),
            'diagnostics': x.diagnostics(err), 'commands': list(commands)}


def main():
    cases = g.cases()
    table = x.read_jsonl(ROOT / 'tests/xargs/supplemental-gnu.jsonl')
    x.validate_table(table, cases)
    x.require(table[0]['supplemental_generator_sha256'] == x.file_sha(ROOT / 'ci/xargs-supplemental-cases.py'), 'stale supplemental generator')
    x.require(table[0]['supplemental_recorder_sha256'] == '0129f8420a60f74a48bde5ba0db517f19b895e39a5a6b1138aef73bc15dcc376', 'unknown supplemental recorder')
    evidence = ROOT / 'target/xargs'
    evidence.mkdir(parents=True, exist_ok=True)
    work = pathlib.Path(tempfile.mkdtemp(prefix='supplement-', dir=evidence))
    failed = rows = compared = blocked = 0
    for tier in ('native', 'release'):
        for case, entry in zip(cases, table[1:]):
            want = entry['result']
            dependency = ''
            if case['name'] == 'xb-oracle-utf8':
                dependency = 'raw-byte-exec'
                want = refusal('xargs: passing an argument that is not UTF-8 to a command is not implemented in this build yet', entry['result']['commands'][:1])
            elif case['name'] == 'xb-oracle-s-overflow':
                dependency = 'host-exec-limits'
                value = case['argv'][1]
                want = refusal("xargs: option '-s' with value '%s' above 131072 is not implemented in this build yet" % value)
            dest = work / tier / case['name']
            dest.mkdir(parents=True)
            try:
                got = x.run_case(ROOT / 'target' / tier / 'xargs', ROOT / 'target/helpers/xprobe', case, dest)
                fields = x.different(want, got)
            except x.Refused as error:
                got = {'harness_error': str(error)}
                fields = ['invalid-or-unclassified-result']
            rows += 1
            failed += bool(fields)
            if dependency:
                blocked += 1
                print('NOT-MEASURED GNU-equality name=%s tier=%s reason=%s' % (case['name'], tier, dependency))
                if not fields:
                    print('DEPENDENCY-CHECK %s tier=%s exact-refusal=ok prior-vectors=checked' % (case['name'], tier))
            else:
                compared += 1
            if fields:
                (dest / 'difference.json').write_text(json.dumps({'gnu': entry['result'], 'want': want, 'got': got}, indent=2) + '\n')
            if fields or not dependency:
                print(('FAIL ' if fields else 'PASS ') + case['name'] + ' tier=' + tier + ' fields=' + (','.join(fields) or '-'))
    assert rows == 82 and compared == 78 and blocked == 4
    print('XARGS-SUPPLEMENT rows=82 GNU-equality=78 dependency-checks=4 failed=%d evidence=%s' % (failed, work))
    return int(bool(failed))


if __name__ == '__main__':
    sys.exit(main())
